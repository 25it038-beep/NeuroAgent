from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Request, status

from .config import get_settings
from .db import db_session, utc_now

_ph = PasswordHasher(time_cost=2, memory_cost=65536, parallelism=2)

# In-memory sliding window rate limiter
_rate_buckets: dict[str, list[float]] = defaultdict(list)

SECRET_FILE_PATTERNS = {
    ".env",
    ".env.local",
    ".env.production",
    ".env.development",
    "id_rsa",
    "id_ed25519",
    "credentials.json",
    "token.json",
}


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    if not password or not password_hash:
        return False
    try:
        return _ph.verify(password_hash, password)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _get_fernet() -> Fernet:
    key = get_settings().ENCRYPTION_KEY
    if not key:
        raise RuntimeError("NEURO_ENCRYPTION_KEY is not configured")
    return Fernet(key.encode("utf-8") if isinstance(key, str) else key)


def encrypt_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    if not ciphertext:
        return ""
    try:
        return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        return ""


def create_access_token(user_id: str, email: str, session_id: str) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "email": email,
        "sid": session_id,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.ACCESS_TOKEN_TTL_MIN)).timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm="HS256")


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=["HS256"])
        if payload.get("type") != "access":
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token type")
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication token")


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def verify_totp(secret: str, code: str) -> bool:
    if not secret or not code:
        return False
    totp = pyotp.TOTP(secret)
    return totp.verify(code.strip(), valid_window=1)


def check_rate_limit(key: str, limit: int, window_sec: int) -> None:
    now = time.time()
    cutoff = now - window_sec
    bucket = [t for t in _rate_buckets[key] if t > cutoff]
    if len(bucket) >= limit:
        _rate_buckets[key] = bucket
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please wait before retrying.",
        )
    bucket.append(now)
    _rate_buckets[key] = bucket


def get_client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",")[0].strip()[:64]
    if request.client:
        return request.client.host[:64]
    return "unknown"


def user_workspace_root(owner_id: str) -> Path:
    root = get_settings().WORKSPACES_DIR / owner_id
    root.mkdir(parents=True, exist_ok=True)
    return root


def project_workspace_dir(owner_id: str, project_id: str) -> Path:
    pdir = user_workspace_root(owner_id) / project_id
    pdir.mkdir(parents=True, exist_ok=True)
    return pdir


def safe_resolve_workspace_path(owner_id: str, project_id: str, rel_path: str) -> Path:
    base = project_workspace_dir(owner_id, project_id).resolve()
    cleaned = (rel_path or "").lstrip("/\\")
    if not cleaned:
        return base
    target = (base / cleaned).resolve()
    if target != base and base not in target.parents:
        raise HTTPException(status_code=400, detail="Path escapes project workspace")
    return target


def is_secret_filename(filename: str) -> bool:
    name = Path(filename).name.lower()
    if name in SECRET_FILE_PATTERNS or name.startswith(".env."):
        return True
    if name.endswith((".pem", ".key", ".p12", ".pfx")):
        return True
    return False


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def audit_log(
    user_id: str | None,
    action: str,
    resource_type: str = "",
    resource_id: str = "",
    ip_address: str = "",
    details: dict[str, Any] | None = None,
) -> None:
    try:
        with db_session() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (id, user_id, action, resource_type, resource_id, ip_address, details_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    user_id,
                    action,
                    resource_type,
                    resource_id,
                    ip_address,
                    json.dumps(details or {}),
                    utc_now(),
                ),
            )
    except Exception:
        pass
