"""SQLite persistence for publication drafts and per-platform jobs.

No network calls or platform publishing are performed in this module.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

STATUSES = ("draft", "planned", "cancelled")
PLATFORMS = ("youtube", "tiktok", "instagram", "facebook", "vk", "telegram", "max", "google_business_profile", "yandex_maps")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_schedule(local_value: datetime, timezone_name: str) -> str:
    """Convert a timezone-aware or local wall-clock datetime to UTC ISO format."""
    try:
        zone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Неизвестный часовой пояс: {timezone_name}") from exc
    if local_value.tzinfo is None:
        # Validate wall-clock times around DST transitions instead of silently
        # accepting a nonexistent or ambiguous local time.
        first = local_value.replace(tzinfo=zone, fold=0)
        second = local_value.replace(tzinfo=zone, fold=1)
        roundtrip_first = first.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None)
        roundtrip_second = second.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None)
        valid_first = roundtrip_first == local_value
        valid_second = roundtrip_second == local_value
        if not valid_first and not valid_second:
            raise ValueError("Это локальное время не существует из-за перехода на летнее/зимнее время.")
        if valid_first and valid_second and first.utcoffset() != second.utcoffset():
            raise ValueError("Это локальное время неоднозначно из-за перехода на зимнее время. Выберите другое время.")
        local_value = first if valid_first else second
    return local_value.astimezone(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def initialize(db_path: str | Path) -> None:
    with connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS publishing_media (
                media_key TEXT PRIMARY KEY,
                original_name TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                mime_type TEXT NOT NULL,
                size_bytes INTEGER NOT NULL CHECK(size_bytes > 0),
                sha256 TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS publication_jobs (
                job_id TEXT PRIMARY KEY,
                source_post_id TEXT,
                media_key TEXT,
                platform TEXT NOT NULL CHECK(platform IN
                    ('youtube','tiktok','instagram','facebook','vk','telegram','max','google_business_profile','yandex_maps')),
                account_id TEXT,
                title TEXT NOT NULL DEFAULT '',
                caption TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                platform_payload TEXT NOT NULL DEFAULT '{}',
                scheduled_at_utc TEXT,
                timezone_name TEXT NOT NULL DEFAULT 'UTC',
                status TEXT NOT NULL CHECK(status IN ('draft','planned','cancelled')),
                idempotency_key TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(media_key) REFERENCES publishing_media(media_key)
            );

            CREATE INDEX IF NOT EXISTS idx_publication_jobs_schedule
                ON publication_jobs(status, scheduled_at_utc);
            CREATE INDEX IF NOT EXISTS idx_publication_jobs_platform
                ON publication_jobs(platform, created_at DESC);

            CREATE TABLE IF NOT EXISTS publication_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                timestamp_utc TEXT NOT NULL,
                safe_details TEXT NOT NULL DEFAULT '{}',
                FOREIGN KEY(job_id) REFERENCES publication_jobs(job_id) ON DELETE CASCADE
            );
            """
        )


def register_media(db_path: str | Path, media: dict[str, Any]) -> str:
    """Register media and return the canonical key (deduplicated by SHA-256)."""
    with connect(db_path) as conn:
        existing = conn.execute(
            "SELECT media_key FROM publishing_media WHERE sha256=?",
            (media["sha256"],),
        ).fetchone()
        if existing:
            return str(existing["media_key"])
        media_key = str(media["media_key"])
        conn.execute(
            """INSERT INTO publishing_media
               (media_key, original_name, stored_name, mime_type, size_bytes, sha256, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                media_key, media["original_name"], media["stored_name"],
                media["mime_type"], int(media["size_bytes"]), media["sha256"], utc_now(),
            ),
        )
        return media_key


def create_jobs(
    db_path: str | Path,
    *,
    platforms: Iterable[str],
    title: str = "",
    caption: str = "",
    description: str = "",
    media_key: str | None = None,
    scheduled_at_utc: str | None = None,
    timezone_name: str = "UTC",
    status: str = "draft",
    source_post_id: str | None = None,
    platform_payloads: dict[str, dict[str, Any]] | None = None,
) -> list[str]:
    selected = list(dict.fromkeys(platforms))
    if not selected:
        raise ValueError("Выберите хотя бы одну площадку.")
    invalid = sorted(set(selected) - set(PLATFORMS))
    if invalid:
        raise ValueError("Неподдерживаемые площадки: " + ", ".join(invalid))
    if status not in STATUSES:
        raise ValueError("Недопустимый статус задачи.")
    if status == "planned" and not scheduled_at_utc:
        raise ValueError("Для запланированной задачи укажите дату и время.")
    if scheduled_at_utc:
        parsed = datetime.fromisoformat(scheduled_at_utc)
        if parsed.tzinfo is None:
            raise ValueError("Время расписания должно содержать часовой пояс.")
        scheduled_at_utc = parsed.astimezone(timezone.utc).isoformat(timespec="seconds")

    now = utc_now()
    payloads = platform_payloads or {}
    job_ids: list[str] = []
    with connect(db_path) as conn:
        for platform in selected:
            job_id = uuid.uuid4().hex
            idempotency_key = hashlib.sha256(
                f"{job_id}:{platform}:{media_key or ''}".encode("utf-8")
            ).hexdigest()
            conn.execute(
                """INSERT INTO publication_jobs
                   (job_id, source_post_id, media_key, platform, title, caption, description,
                    platform_payload, scheduled_at_utc, timezone_name, status, idempotency_key,
                    created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    job_id, source_post_id, media_key, platform, title, caption, description,
                    json.dumps(payloads.get(platform, {}), ensure_ascii=False),
                    scheduled_at_utc, timezone_name, status, idempotency_key, now, now,
                ),
            )
            conn.execute(
                "INSERT INTO publication_events(job_id,event_type,timestamp_utc,safe_details) VALUES(?,?,?,?)",
                (job_id, "created", now, json.dumps({"status": status}, ensure_ascii=False)),
            )
            job_ids.append(job_id)
    return job_ids


def list_jobs(db_path: str | Path, limit: int = 100) -> list[dict[str, Any]]:
    with connect(db_path) as conn:
        rows = conn.execute(
            """SELECT j.*, m.original_name AS media_name
               FROM publication_jobs j
               LEFT JOIN publishing_media m ON m.media_key=j.media_key
               ORDER BY COALESCE(j.scheduled_at_utc, j.created_at) DESC
               LIMIT ?""",
            (max(1, min(int(limit), 500)),),
        ).fetchall()
    return [dict(row) for row in rows]


def list_media(db_path: str | Path) -> list[dict[str, Any]]:
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM publishing_media ORDER BY created_at DESC"
        ).fetchall()
    return [dict(row) for row in rows]


def get_events(db_path: str | Path, job_id: str) -> list[dict[str, Any]]:
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT event_type,timestamp_utc,safe_details FROM publication_events WHERE job_id=? ORDER BY event_id",
            (job_id,),
        ).fetchall()
    return [dict(row) for row in rows]
