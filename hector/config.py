"""Configuration — a flat .env, nothing else."""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str = os.environ.get("GEMINI_API_KEY", "")
    gemini_model: str = os.environ.get("GEMINI_MODEL", "gemini-flash-lite-latest")
    telegram_bot_token: str = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    allowed_chat_ids: frozenset[str] = field(
        default_factory=lambda: frozenset(
            c.strip()
            for c in os.environ.get("ALLOWED_CHAT_IDS", "").split(",")
            if c.strip()
        )
    )


settings = Settings()
