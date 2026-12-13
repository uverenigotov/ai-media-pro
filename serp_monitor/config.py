"""Configuration for SERP Monitor. Secrets are read from environment only."""
from __future__ import annotations

from dataclasses import dataclass
import os

DEFAULT_LOCATION = "Армавир"
DEFAULT_QUERIES = (
    "ремонт телевизоров Армавир",
    "ремонт LED телевизоров Армавир",
    "ремонт LCD телевизоров Армавир",
    "мастер по ремонту телевизоров Армавир",
    "ремонт телевизоров на дому Армавир",
)


@dataclass(frozen=True)
class Settings:
    location: str = DEFAULT_LOCATION
    queries: tuple[str, ...] = DEFAULT_QUERIES
    database_url: str | None = None
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            location=os.getenv("SERP_LOCATION", DEFAULT_LOCATION),
            queries=DEFAULT_QUERIES,
            database_url=os.getenv("SERP_DATABASE_URL") or os.getenv("DATABASE_URL"),
            telegram_bot_token=os.getenv("SERP_TELEGRAM_BOT_TOKEN"),
            telegram_chat_id=os.getenv("SERP_TELEGRAM_CHAT_ID"),
        )

    def readiness(self) -> dict[str, bool]:
        return {
            "database_configured": bool(self.database_url),
            "telegram_configured": bool(self.telegram_bot_token and self.telegram_chat_id),
            "collector_configured": False,
        }
