from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from telethon import TelegramClient
from telethon.tl.functions.channels import CreateChannelRequest

from .config import get_settings
from .db import db_session, utc_now


def get_mtproto_config() -> tuple[int, str, Path, str]:
    api_id = int(os.getenv("TELEGRAM_API_ID", "0") or "0")
    api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()
    session_path = get_settings().DATA_DIR / "neuro_tg"
    chat_id = os.getenv("TELEGRAM_ARCHIVE_CHAT_ID", "").strip()
    return api_id, api_hash, session_path, chat_id


def is_mtproto_ready() -> bool:
    api_id, api_hash, session_path, _ = get_mtproto_config()
    return bool(api_id and api_hash and session_path.with_suffix(".session").exists())


async def ensure_archive_channel(client: TelegramClient) -> int:
    _, _, _, chat_id = get_mtproto_config()
    if chat_id:
        return int(chat_id)
    res = await client(
        CreateChannelRequest(
            title="NEURO Data Archive",
            about="Private encrypted backup & project archive for NEURO (HS AI Solutions)",
            megagroup=False,
        )
    )
    channel = res.chats[0]
    new_id = int(f"-100{channel.id}")
    env_p = Path("/data/workspace/neuro/.env")
    if env_p.exists():
        txt = env_p.read_text()
        if "TELEGRAM_ARCHIVE_CHAT_ID=" not in txt:
            env_p.write_text(txt.rstrip() + f"\nTELEGRAM_ARCHIVE_CHAT_ID={new_id}\n")
            os.chmod(env_p, 0o600)
    os.environ["TELEGRAM_ARCHIVE_CHAT_ID"] = str(new_id)
    return new_id


async def mtproto_upload_file(
    owner_id: str,
    project_id: str,
    file_path: Path,
    filename: str,
    mime_type: str,
) -> dict[str, Any]:
    api_id, api_hash, session_path, _ = get_mtproto_config()
    if not is_mtproto_ready():
        raise HTTPException(
            status_code=503,
            detail="Telegram MTProto session is not authorized yet. Run scripts/setup_telegram_mtproto.py in the server terminal.",
        )
    raw = file_path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()

    client = TelegramClient(str(session_path), api_id, api_hash)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise HTTPException(status_code=503, detail="Telegram MTProto session expired; re-run setup_telegram_mtproto.py")
        target_chat = await ensure_archive_channel(client)
        msg = await client.send_file(
            target_chat,
            str(file_path),
            caption=f"NEURO Archive | project={project_id} | sha256={sha[:12]}",
        )
    finally:
        await client.disconnect()

    archive_id = str(uuid.uuid4())
    now = utc_now()
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO telegram_archives (
                id, owner_id, project_id, telegram_file_id, telegram_message_id,
                filename, mime_type, size_bytes, sha256, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (archive_id, owner_id, project_id, f"mtproto:{target_chat}:{msg.id}", msg.id, filename, mime_type, len(raw), sha, now),
        )
    return {"id": archive_id, "chat_id": target_chat, "message_id": msg.id, "filename": filename, "sha256": sha}
