import asyncio
import os
from pathlib import Path
from dotenv import load_dotenv
from telethon import TelegramClient

load_dotenv("/data/workspace/neuro/.env")
from app.storage_telegram_mtproto import ensure_archive_channel, get_mtproto_config


async def main():
    api_id, api_hash, session_path, _ = get_mtproto_config()
    if not api_id or not api_hash:
        raise SystemExit("TELEGRAM_API_ID and TELEGRAM_API_HASH must be set in /data/workspace/neuro/.env")
    client = TelegramClient(str(session_path), api_id, api_hash)
    await client.start()
    chat_id = await ensure_archive_channel(client)
    print(f"Authenticated! Private archive channel ready: {chat_id}")
    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
