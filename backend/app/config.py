from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from dotenv import load_dotenv

ENV_FILE = Path("/data/workspace/neuro/.env")
if ENV_FILE.exists():
    load_dotenv(ENV_FILE)


class Settings:
    APP_NAME: str = "NEURO"
    ORG_NAME: str = "HS AI Solutions"
    TAGLINE: str = "Intelligence That Builds Possibility."

    ENV: str = os.getenv("NEURO_ENV", "production")
    DATA_DIR: Path = Path(os.getenv("NEURO_DATA_DIR", "/data/workspace/neuro/data"))
    WORKSPACES_DIR: Path = Path(os.getenv("NEURO_WORKSPACES_DIR", "/data/workspace/neuro/workspaces"))
    DB_PATH: Path = DATA_DIR / "neuro.db"

    BACKEND_HOST: str = os.getenv("NEURO_BACKEND_HOST", "127.0.0.1")
    BACKEND_PORT: int = int(os.getenv("NEURO_BACKEND_PORT", "8000"))
    FRONTEND_URL: str = os.getenv("NEURO_FRONTEND_URL", "http://127.0.0.1:3000")

    CORS_ORIGINS: list[str] = [
        o.strip()
        for o in os.getenv("CORS_ORIGINS", "http://127.0.0.1:3000,http://localhost:3000").split(",")
        if o.strip()
    ]

    JWT_SECRET: str = os.getenv("NEURO_JWT_SECRET", "")
    ENCRYPTION_KEY: str = os.getenv("NEURO_ENCRYPTION_KEY", "")
    ACCESS_TOKEN_TTL_MIN: int = int(os.getenv("ACCESS_TOKEN_TTL_MIN", "30"))
    REFRESH_TOKEN_TTL_DAYS: int = int(os.getenv("REFRESH_TOKEN_TTL_DAYS", "7"))

    MACHINE_VAI_API_KEY: str = os.getenv("MACHINE_VAI_API_KEY", "").strip()
    MACHINE_VAI_BASE_URL: str = os.getenv("MACHINE_VAI_BASE_URL", "").strip().rstrip("/")
    MACHINE_VAI_MODEL: str = os.getenv("MACHINE_VAI_MODEL", "").strip()

    NVIDIA_API_KEY: str = os.getenv("NVIDIA_API_KEY", "").strip()
    NVIDIA_MODEL: str = os.getenv("NVIDIA_MODEL", "qwen/qwen4-35b-a3b").strip()
    NVIDIA_BASE_URL: str = os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1").rstrip("/")

    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    GOOGLE_CLIENT_ID: str = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    GOOGLE_CLIENT_SECRET: str = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    GOOGLE_REDIRECT_URI: str = os.getenv("GOOGLE_REDIRECT_URI", "").strip()

    DEFAULT_DAILY_TOKEN_QUOTA: int = int(os.getenv("DEFAULT_DAILY_TOKEN_QUOTA", "250000"))
    MAX_TASK_STEPS: int = int(os.getenv("MAX_TASK_STEPS", "10"))
    SUBPROCESS_TIMEOUT_SEC: int = int(os.getenv("SUBPROCESS_TIMEOUT_SEC", "45"))
    MAX_CONCURRENT_TASKS: int = int(os.getenv("MAX_CONCURRENT_TASKS", "3"))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    s = Settings()
    s.DATA_DIR.mkdir(parents=True, exist_ok=True)
    s.WORKSPACES_DIR.mkdir(parents=True, exist_ok=True)
    return s
