"""Safe status command; it does not contact external services."""
from __future__ import annotations

import json

from .config import Settings


def main() -> int:
    settings = Settings.from_env()
    print(json.dumps({
        "module": "SERP MONITOR",
        "version": "0.1.0",
        "mode": "scaffold_only",
        "location": settings.location,
        "queries": list(settings.queries),
        "readiness": settings.readiness(),
        "collection_started": False,
        "database_changed": False,
        "telegram_message_sent": False,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
