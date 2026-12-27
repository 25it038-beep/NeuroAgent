from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import get_settings
from .db import db_session, utc_now
from .security import (
    audit_log,
    check_rate_limit,
    create_access_token,
    decode_access_token,
    decrypt_secret,
    encrypt_secret,
    generate_totp_secret,
    get_client_ip,
    hash_password,
    hash_token,
    verify_password,
    verify_totp,
)

bearer_scheme = HTTPBearer(auto_error=False)


def _issue_session_tokens(conn: Any, user_row: Any, request: Request) -> dict[str, Any]:
    settings = get_settings()
    session_id = str(uuid.uuid4())
    refresh_token = secrets.token_urlsafe(48)
    refresh_hash = hash_token(refresh_token)
    now = datetime.now(timezone.utc)
    expires_at = (now + timedelta(days=settings.REFRESH_TOKEN_TTL_DAYS)).isoformat()
    ua = (request.headers.get("user-agent") or "")[:255]
    ip = get_client_ip(request)

    conn.execute(
        """
        INSERT INTO sessions (id, user_id, refresh_token_hash, user_agent, ip_address, revoked, expires_at, created_at)
        VALUES (?, ?, ?, ?, ?, 0, ?, ?)
        """,
        (session_id, user_row["id"], refresh_hash, ua, ip, expires_at, utc_now()),
    )
    access_token = create_access_token(user_row["id"], user_row["email"], session_id)
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": settings.ACCESS_TOKEN_TTL_MIN * 60,
        "session_id": session_id,
    }


def get_current_user(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict[str, Any]:
    token = creds.credentials if creds else request.cookies.get("neuro_access_token")
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")

    payload = decode_access_token(token)
    user_id = payload.get("sub")
    session_id = payload.get("sid")
    if not user_id or not session_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session payload")

    with db_session() as conn:
        sess = conn.execute(
            "SELECT id, revoked, expires_at FROM sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        ).fetchone()
        if not sess or sess["revoked"]:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has been revoked")
        if datetime.now(timezone.utc) >= datetime.fromisoformat(sess["expires_at"]):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired")

        user = conn.execute(
            """
            SELECT id, email, name, email_verified, totp_enabled, token_quota_daily, tokens_used_today, quota_reset_at, created_at
            FROM users WHERE id = ?
            """,
            (user_id,),
        ).fetchone()
        if not user:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
        if not user["email_verified"]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Email verification required")

        result = dict(user)
        result["session_id"] = session_id
        return result


def register_user(email: str, name: str, password: str, request: Request) -> dict[str, Any]:
    ip = get_client_ip(request)
    check_rate_limit(f"register:{ip}", limit=10, window_sec=300)

    clean_email = email.strip().lower()
    clean_name = name.strip()
    if len(password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")

    user_id = str(uuid.uuid4())
    verification_token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    quota_reset = (now + timedelta(days=1)).isoformat()
    settings = get_settings()

    with db_session() as conn:
        existing = conn.execute("SELECT id FROM users WHERE email = ?", (clean_email,)).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="An account with this email already exists")

        conn.execute(
            """
            INSERT INTO users (
                id, email, name, password_hash, email_verified, verification_token,
                token_quota_daily, tokens_used_today, quota_reset_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 0, ?, ?, 0, ?, ?, ?)
            """,
            (
                user_id,
                clean_email,
                clean_name,
                hash_password(password),
                hash_token(verification_token),
                settings.DEFAULT_DAILY_TOKEN_QUOTA,
                quota_reset,
                now_iso,
                now_iso,
            ),
        )

    audit_log(user_id, "user.register", "user", user_id, ip, {"email": clean_email})
    return {
        "user_id": user_id,
        "email": clean_email,
        "name": clean_name,
        "email_verified": False,
        "verification_token": verification_token,
    }


def verify_user_email(token: str, request: Request) -> dict[str, Any]:
    ip = get_client_ip(request)
    token_hash = hash_token(token.strip())
    with db_session() as conn:
        user = conn.execute(
            "SELECT id, email, email_verified FROM users WHERE verification_token = ?",
            (token_hash,),
        ).fetchone()
        if not user:
            raise HTTPException(status_code=400, detail="Invalid or expired verification token")
        conn.execute(
            "UPDATE users SET email_verified = 1, verification_token = NULL, updated_at = ? WHERE id = ?",
            (utc_now(), user["id"]),
        )
    audit_log(user["id"], "user.verify_email", "user", user["id"], ip)
    return {"verified": True, "email": user["email"]}


def login_user(email: str, password: str, totp_code: str | None, request: Request) -> dict[str, Any]:
    ip = get_client_ip(request)
    clean_email = email.strip().lower()
    check_rate_limit(f"login:{ip}:{clean_email}", limit=15, window_sec=300)

    with db_session() as conn:
        user = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
        if not user:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")

        if user["locked_until"]:
            locked_until = datetime.fromisoformat(user["locked_until"])
            if datetime.now(timezone.utc) < locked_until:
                raise HTTPException(status_code=429, detail="Account temporarily locked due to failed attempts")

        if not verify_password(password, user["password_hash"] or ""):
            fails = int(user["failed_login_count"]) + 1
            locked_until_val = None
            if fails >= 5:
                locked_until_val = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
            conn.execute(
                "UPDATE users SET failed_login_count = ?, locked_until = ?, updated_at = ? WHERE id = ?",
                (fails, locked_until_val, utc_now(), user["id"]),
            )
            audit_log(user["id"], "user.login_failed", "user", user["id"], ip, {"attempts": fails})
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")

        if not user["email_verified"]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Please verify your email before logging in")

        if user["totp_enabled"]:
            secret = decrypt_secret(user["totp_secret_enc"] or "")
            if not totp_code or not verify_totp(secret, totp_code):
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Two-factor authentication code required or invalid")

        conn.execute(
            "UPDATE users SET failed_login_count = 0, locked_until = NULL, updated_at = ? WHERE id = ?",
            (utc_now(), user["id"]),
        )
        tokens = _issue_session_tokens(conn, user, request)

    audit_log(user["id"], "user.login", "session", tokens["session_id"], ip)
    return {
        **tokens,
        "user": {
            "id": user["id"],
            "email": user["email"],
            "name": user["name"],
            "email_verified": bool(user["email_verified"]),
            "totp_enabled": bool(user["totp_enabled"]),
        },
    }


def rotate_refresh_token(refresh_token: str, request: Request) -> dict[str, Any]:
    ip = get_client_ip(request)
    rhash = hash_token(refresh_token.strip())
    with db_session() as conn:
        sess = conn.execute("SELECT * FROM sessions WHERE refresh_token_hash = ?", (rhash,)).fetchone()
        if not sess or sess["revoked"]:
            if sess:
                # Possible token reuse attack -> revoke all user sessions
                conn.execute("UPDATE sessions SET revoked = 1 WHERE user_id = ?", (sess["user_id"],))
                audit_log(sess["user_id"], "session.reuse_detected", "session", sess["id"], ip)
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or revoked refresh token")

        if datetime.now(timezone.utc) >= datetime.fromisoformat(sess["expires_at"]):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token expired")

        user = conn.execute("SELECT * FROM users WHERE id = ?", (sess["user_id"],)).fetchone()
        if not user:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")

        conn.execute("UPDATE sessions SET revoked = 1 WHERE id = ?", (sess["id"],))
        tokens = _issue_session_tokens(conn, user, request)
    audit_log(user["id"], "session.refresh", "session", tokens["session_id"], ip)
    return tokens


def revoke_session(user_id: str, session_id: str, request: Request) -> None:
    with db_session() as conn:
        conn.execute("UPDATE sessions SET revoked = 1 WHERE id = ? AND user_id = ?", (session_id, user_id))
    audit_log(user_id, "user.logout", "session", session_id, get_client_ip(request))


def setup_totp_for_user(user_id: str, email: str) -> dict[str, str]:
    secret = generate_totp_secret()
    enc = encrypt_secret(secret)
    with db_session() as conn:
        conn.execute(
            "UPDATE users SET totp_secret_enc = ?, updated_at = ? WHERE id = ?",
            (enc, utc_now(), user_id),
        )
    import pyotp
    uri = pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="NEURO by HS AI Solutions")
    return {"secret": secret, "otpauth_uri": uri}


def enable_totp_for_user(user_id: str, code: str) -> bool:
    with db_session() as conn:
        row = conn.execute("SELECT totp_secret_enc FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row or not row["totp_secret_enc"]:
            raise HTTPException(status_code=400, detail="TOTP not initialized")
        secret = decrypt_secret(row["totp_secret_enc"])
        if not verify_totp(secret, code):
            raise HTTPException(status_code=400, detail="Invalid 2FA verification code")
        conn.execute("UPDATE users SET totp_enabled = 1, updated_at = ? WHERE id = ?", (utc_now(), user_id))
    return True
