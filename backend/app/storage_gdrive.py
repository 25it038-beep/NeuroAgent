from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException

from .config import get_settings
from .db import db_session, utc_now
from .security import decrypt_secret, encrypt_secret

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
DRIVE_FILES_URL = "https://www.googleapis.com/drive/v3/files"
DRIVE_UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file email"


def is_google_configured() -> bool:
    s = get_settings()
    return bool(s.GOOGLE_CLIENT_ID and s.GOOGLE_CLIENT_SECRET and s.GOOGLE_REDIRECT_URI)


def build_google_auth_url(state: str) -> str:
    s = get_settings()
    if not is_google_configured():
        raise HTTPException(status_code=503, detail="Google Drive OAuth is not configured on the server.")
    params = {
        "client_id": s.GOOGLE_CLIENT_ID,
        "redirect_uri": s.GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": DRIVE_SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


async def exchange_google_code(user_id: str, code: str) -> dict[str, Any]:
    s = get_settings()
    if not is_google_configured():
        raise HTTPException(status_code=503, detail="Google Drive OAuth is not configured")
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": s.GOOGLE_CLIENT_ID,
                "client_secret": s.GOOGLE_CLIENT_SECRET,
                "redirect_uri": s.GOOGLE_REDIRECT_URI,
                "grant_type": "authorization_code",
            },
        )
    if resp.status_code >= 400:
        raise HTTPException(status_code=502, detail="Failed to exchange Google OAuth code")
    tok = resp.json()
    access_token = tok.get("access_token", "")
    refresh_token = tok.get("refresh_token", "")
    expires_in = int(tok.get("expires_in", 3600))
    expiry = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()

    with db_session() as conn:
        existing = conn.execute("SELECT encrypted_refresh_token FROM google_tokens WHERE user_id = ?", (user_id,)).fetchone()
        enc_refresh = encrypt_secret(refresh_token) if refresh_token else (existing["encrypted_refresh_token"] if existing else "")
        conn.execute(
            """
            INSERT INTO google_tokens (user_id, encrypted_access_token, encrypted_refresh_token, token_expiry, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                encrypted_access_token = excluded.encrypted_access_token,
                encrypted_refresh_token = excluded.encrypted_refresh_token,
                token_expiry = excluded.token_expiry,
                updated_at = excluded.updated_at
            """,
            (user_id, encrypt_secret(access_token), enc_refresh, expiry, utc_now()),
        )
    return {"connected": True}


async def _get_valid_access_token(user_id: str) -> str:
    s = get_settings()
    with db_session() as conn:
        row = conn.execute("SELECT * FROM google_tokens WHERE user_id = ?", (user_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=400, detail="Google Drive is not connected for this account")

    access = decrypt_secret(row["encrypted_access_token"])
    expiry = datetime.fromisoformat(row["token_expiry"]) if row["token_expiry"] else datetime.now(timezone.utc)
    if access and datetime.now(timezone.utc) < expiry - timedelta(minutes=2):
        return access

    refresh = decrypt_secret(row["encrypted_refresh_token"])
    if not refresh:
        raise HTTPException(status_code=401, detail="Google Drive refresh token missing; please reconnect")

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": s.GOOGLE_CLIENT_ID,
                "client_secret": s.GOOGLE_CLIENT_SECRET,
                "refresh_token": refresh,
                "grant_type": "refresh_token",
            },
        )
    if resp.status_code >= 400:
        raise HTTPException(status_code=502, detail="Failed to refresh Google Drive token")
    tok = resp.json()
    new_access = tok["access_token"]
    new_expiry = (datetime.now(timezone.utc) + timedelta(seconds=int(tok.get("expires_in", 3600)))).isoformat()
    with db_session() as conn:
        conn.execute(
            "UPDATE google_tokens SET encrypted_access_token = ?, token_expiry = ?, updated_at = ? WHERE user_id = ?",
            (encrypt_secret(new_access), new_expiry, utc_now(), user_id),
        )
    return new_access


async def _ensure_folder(token: str, name: str, parent_id: str | None = None) -> str:
    q = f"name = '{name}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    if parent_id:
        q += f" and '{parent_id}' in parents"
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get(DRIVE_FILES_URL, headers=headers, params={"q": q, "fields": "files(id,name)"})
        files = resp.json().get("files", [])
        if files:
            return files[0]["id"]
        meta: dict[str, Any] = {"name": name, "mimeType": "application/vnd.google-apps.folder"}
        if parent_id:
            meta["parents"] = [parent_id]
        c_resp = await client.post(DRIVE_FILES_URL, headers=headers, json=meta, params={"fields": "id"})
        return c_resp.json()["id"]


async def upload_file_to_gdrive(owner_id: str, project_name: str, file_path: Path, filename: str, mime_type: str) -> dict[str, Any]:
    token = await _get_valid_access_token(owner_id)
    root_id = await _ensure_folder(token, "NEURO Projects")
    proj_folder_id = await _ensure_folder(token, project_name[:80], parent_id=root_id)

    raw = file_path.read_bytes()
    metadata = json.dumps({"name": filename, "parents": [proj_folder_id]}).encode("utf-8")
    boundary = "neuro_drive_boundary_7f8a9b"
    body = (
        f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode("utf-8")
        + metadata
        + f"\r\n--{boundary}\r\nContent-Type: {mime_type}\r\n\r\n".encode("utf-8")
        + raw
        + f"\r\n--{boundary}--\r\n".encode("utf-8")
    )
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": f"multipart/related; boundary={boundary}",
    }
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            f"{DRIVE_UPLOAD_URL}?uploadType=multipart&fields=id,name,webViewLink",
            headers=headers,
            content=body,
        )
    if resp.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"Google Drive upload failed ({resp.status_code})")
    return resp.json()


async def disconnect_gdrive(user_id: str) -> None:
    with db_session() as conn:
        row = conn.execute("SELECT encrypted_access_token FROM google_tokens WHERE user_id = ?", (user_id,)).fetchone()
        conn.execute("DELETE FROM google_tokens WHERE user_id = ?", (user_id,))
    if row:
        token = decrypt_secret(row["encrypted_access_token"])
        if token:
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    await client.post(GOOGLE_REVOKE_URL, params={"token": token})
            except Exception:
                pass
