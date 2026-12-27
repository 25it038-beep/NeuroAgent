from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any

import httpx
from fastapi import HTTPException

from .config import get_settings
from .db import db_session, utc_now

TELEGRAM_MAX_BOT_FILE_BYTES = 50 * 1024 * 1024  # 50 MB Bot API limit


def is_telegram_configured() -> bool:
    s = get_settings()
    return bool(s.TELEGRAM_BOT_TOKEN and s.TELEGRAM_CHAT_ID)


async def upload_file_to_telegram(
    owner_id: str,
    project_id: str,
    file_path: Path,
    filename: str,
    mime_type: str,
    artifact_id: str | None = None,
) -> dict[str, Any]:
    s = get_settings()
    if not is_telegram_configured():
        raise HTTPException(status_code=503, detail="Telegram storage is not configured (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID missing).")

    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Local file not found for Telegram upload")

    raw = file_path.read_bytes()
    if len(raw) > TELEGRAM_MAX_BOT_FILE_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds Telegram Bot API 50 MB upload limit")

    sha = hashlib.sha256(raw).hexdigest()
    url = f"https://api.telegram.org/bot{s.TELEGRAM_BOT_TOKEN}/sendDocument"
    caption = f"NEURO Archive | project={project_id} | sha256={sha[:12]}"

    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            url,
            data={"chat_id": s.TELEGRAM_CHAT_ID, "caption": caption},
            files={"document": (filename, raw, mime_type)},
        )
    if resp.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"Telegram API error ({resp.status_code})")

    payload = resp.json()
    if not payload.get("ok"):
        raise HTTPException(status_code=502, detail=f"Telegram upload rejected: {payload.get('description', 'unknown error')}")

    msg = payload["result"]
    doc = msg.get("document") or {}
    tg_file_id = doc.get("file_id")
    if not tg_file_id:
        raise HTTPException(status_code=502, detail="Telegram did not return a file_id")

    archive_id = str(uuid.uuid4())
    now = utc_now()
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO telegram_archives (
                id, owner_id, project_id, artifact_id, telegram_file_id, telegram_message_id,
                filename, mime_type, size_bytes, sha256, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (archive_id, owner_id, project_id, artifact_id, tg_file_id, msg.get("message_id"), filename, mime_type, len(raw), sha, now),
        )

    return {
        "id": archive_id,
        "filename": filename,
        "size_bytes": len(raw),
        "sha256": sha,
        "telegram_message_id": msg.get("message_id"),
        "created_at": now,
    }


async def download_from_telegram(owner_id: str, archive_id: str) -> tuple[bytes, str, str]:
    s = get_settings()
    if not s.TELEGRAM_BOT_TOKEN:
        raise HTTPException(status_code=503, detail="TELEGRAM_BOT_TOKEN is not configured")

    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM telegram_archives WHERE id = ? AND owner_id = ?",
            (archive_id, owner_id),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Telegram archive not found")

    async with httpx.AsyncClient(timeout=60.0) as client:
        meta_resp = await client.get(
            f"https://api.telegram.org/bot{s.TELEGRAM_BOT_TOKEN}/getFile",
            params={"file_id": row["telegram_file_id"]},
        )
        meta = meta_resp.json()
        if not meta.get("ok"):
            raise HTTPException(status_code=404, detail="File no longer available on Telegram")
        tg_path = meta["result"]["file_path"]
        file_resp = await client.get(f"https://api.telegram.org/file/bot{s.TELEGRAM_BOT_TOKEN}/{tg_path}")
        if file_resp.status_code >= 400:
            raise HTTPException(status_code=502, detail="Failed to download file from Telegram")
        data = file_resp.content

    if hashlib.sha256(data).hexdigest() != row["sha256"]:
        raise HTTPException(status_code=502, detail="Telegram file integrity checksum mismatch")

    return data, row["filename"], row["mime_type"]
