"""Entry point: python -m hector"""

import asyncio
import logging
import sys

from hector.bot import loop
from hector.config import settings

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)

missing = [
    name
    for name, val in (
        ("GEMINI_API_KEY", settings.gemini_api_key),
        ("TELEGRAM_BOT_TOKEN", settings.telegram_bot_token),
    )
    if not val
]
if missing:
    sys.exit(f"Missing required .env values: {', '.join(missing)}")

asyncio.run(loop())
