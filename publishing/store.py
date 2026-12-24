"""Publishing persistence for SQLite and Neon PostgreSQL.

No network calls or platform publishing are performed in this module.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

STATUSES = ("draft", "planned", "cancelled")
PLATFORMS = ("youtube", "tiktok", "instagram", "facebook", "vk", "telegram", "max", "google_business_profile", "yandex_maps")

PUBLISHING_DEFAULT_HASHTAGS = (
    "#smm",
    "#контент",
    "#продвижение",
    "#армавиртелеремонт",
    "#ремонтlcdtv",
    "#ремонтledtv",
    "#вейбкодинг",
    "#parfiloff",
    "#уверениготов",
)


def ensure_publishing_hashtags(caption: str) -> str:
    """Append the standard AI MEDIA PRO tags once, preserving existing caption text."""
    import re

    text = str(caption or "").strip()
    existing = {
        tag.casefold()
        for tag in re.findall(r"(?<!\w)#[\w]+", text, flags=re.UNICODE)
    }
    missing = [tag for tag in PUBLISHING_DEFAULT_HASHTAGS if tag.casefold() not in existing]
    if not missing:
        return text
    tags_line = " ".join(missing)
    return "\n\n".join(part for part in (text, tags_line) if part)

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


class DatabaseConnectionError(RuntimeError):
    """Safe database connection error; never includes the connection URL."""


def get_database_url() -> str:
    """Read Neon URL from Streamlit Secrets first, then environment."""
    try:
        import streamlit as st
        value = st.secrets.get("DATABASE_URL")
        if value is not None and str(value).strip():
            return str(value).strip()
    except Exception:
        pass
    return os.getenv("DATABASE_URL", "").strip()


def get_database_provider() -> str:
    return "neon_postgresql" if get_database_url() else "sqlite"


class _ClosingSQLiteConnection(sqlite3.Connection):
    """SQLite connection that commits/rolls back and then releases its file handle."""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


class _PostgresConnection:
    """Small compatibility layer for the existing qmark-based SQLite store API."""

    is_postgres = True

    def __init__(self, raw_connection):
        self.raw = raw_connection

    @staticmethod
    def _sql(statement: str) -> str:
        statement = statement.replace("BEGIN IMMEDIATE", "BEGIN")
        return statement.replace("?", "%s")

    def execute(self, statement: str, parameters=()):
        return self.raw.execute(self._sql(statement), parameters)

    def executemany(self, statement: str, parameters):
        # psycopg 3 exposes executemany() on Cursor, not Connection.
        # Keep the SQLite-compatible adapter API while using the supported
        # PostgreSQL cursor method and closing the cursor deterministically.
        with self.raw.cursor() as cursor:
            cursor.executemany(self._sql(statement), parameters)
        return None

    def executescript(self, script: str):
        for statement in script.split(";"):
            if statement.strip():
                self.raw.execute(statement)
        return None

    def __enter__(self):
        self.raw.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return self.raw.__exit__(exc_type, exc_value, traceback)


def connect(db_path: str | Path):
    database_url = get_database_url()
    if database_url:
        try:
            import psycopg
            from psycopg.rows import dict_row
            raw = psycopg.connect(
                database_url,
                row_factory=dict_row,
                connect_timeout=10,
                prepare_threshold=None,
            )
            return _PostgresConnection(raw)
        except Exception as exc:
            raise DatabaseConnectionError(
                "Не удалось подключиться к Neon PostgreSQL. Проверьте DATABASE_URL и доступность базы."
            ) from exc

    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15, factory=_ClosingSQLiteConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def test_database_connection(db_path: str | Path) -> dict[str, str]:
    """Run a minimal SELECT 1 without exposing credentials."""
    provider = get_database_provider()
    try:
        with connect(db_path) as conn:
            row = conn.execute("SELECT 1 AS connection_ok").fetchone()
            if row is None or int(row["connection_ok"]) != 1:
                raise RuntimeError("Unexpected database test result")
    except DatabaseConnectionError:
        raise
    except Exception as exc:
        raise DatabaseConnectionError(
            "Проверка базы данных не пройдена. Проверьте настройки подключения."
        ) from exc
    return {"provider": provider, "status": "connected"}


def initialize(db_path: str | Path) -> None:
    with connect(db_path) as conn:
        event_id_definition = "BIGSERIAL PRIMARY KEY" if getattr(conn, "is_postgres", False) else "INTEGER PRIMARY KEY AUTOINCREMENT"
        conn.executescript(
            f"""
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
                platform_payload TEXT NOT NULL DEFAULT '{{}}',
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
                event_id {event_id_definition},
                job_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                timestamp_utc TEXT NOT NULL,
                safe_details TEXT NOT NULL DEFAULT '{{}}',
                FOREIGN KEY(job_id) REFERENCES publication_jobs(job_id) ON DELETE CASCADE
            );
            """
        )


def register_media(db_path: str | Path, media: dict[str, Any]) -> str:
    """Register media and return the canonical key (deduplicated by SHA-256).

    When the same bytes are re-imported from Yandex Disk, refresh an existing
    Yandex-backed record to the newly verified remote path. This prevents jobs
    from retaining a stale Disk path after a file was moved or re-imported.
    Local records are never replaced by temporary remote copies.
    """
    with connect(db_path) as conn:
        existing = conn.execute(
            "SELECT media_key, stored_name FROM publishing_media WHERE sha256=?",
            (media["sha256"],),
        ).fetchone()
        if existing:
            existing_key = str(existing["media_key"])
            existing_name = str(existing["stored_name"] or "")
            incoming_name = str(media.get("stored_name") or "")
            if existing_name.startswith("yandex_disk:") and incoming_name.startswith("yandex_disk:"):
                conn.execute(
                    """UPDATE publishing_media
                       SET original_name=?, stored_name=?, mime_type=?, size_bytes=?
                       WHERE media_key=?""",
                    (
                        media["original_name"], incoming_name, media["mime_type"],
                        int(media["size_bytes"]), existing_key,
                    ),
                )
            return existing_key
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

    caption = ensure_publishing_hashtags(caption)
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


def delete_job(db_path: str | Path, job_id: str) -> bool:
    """Delete one local publication record; never interrupt an active delivery."""
    with connect(db_path) as conn:
        conn.execute("BEGIN")
        delivery = conn.execute(
            "SELECT status FROM publication_delivery WHERE job_id=?",
            (job_id,),
        ).fetchone()
        if delivery is not None and str(delivery["status"]) == "processing":
            raise ValueError("Нельзя удалить публикацию во время отправки. Дождитесь завершения операции.")
        deleted = conn.execute(
            "DELETE FROM publication_jobs WHERE job_id=?",
            (job_id,),
        ).rowcount
    return bool(deleted)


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


def migrate_sqlite_to_postgres(db_path: str | Path) -> dict[str, int]:
    """Copy the existing Publishing SQLite data into Neon once, without deleting SQLite.

    An empty legacy marker is treated as incomplete so a migration that ran before
    the SQLite file was available can be safely retried later.
    """
    if get_database_provider() != "neon_postgresql":
        return {"migrated": 0, "rows": 0}

    source_path = Path(db_path)
    with connect(db_path) as destination:
        destination.execute(
            """CREATE TABLE IF NOT EXISTS publishing_migrations (
                migration_key TEXT PRIMARY KEY,
                completed_at TEXT NOT NULL,
                rows_copied TEXT NOT NULL DEFAULT '{}'
            )"""
        )
        marker = destination.execute(
            "SELECT migration_key, rows_copied FROM publishing_migrations WHERE migration_key=?",
            ("sqlite-to-neon-v1",),
        ).fetchone()

        marker_rows: dict[str, int] = {}
        if marker:
            try:
                marker_rows = json.loads(marker["rows_copied"] or "{}")
            except (TypeError, ValueError):
                marker_rows = {}
            if marker_rows:
                return {"migrated": 0, "rows": 0}

        # Do not record a successful migration when the source file is absent.
        # This allows a later app start to retry when the persistent SQLite file
        # becomes available, while leaving Neon and SQLite data untouched.
        if not source_path.is_file():
            return {"migrated": 0, "rows": 0}

        copied: dict[str, int] = {}
        source = sqlite3.connect(
            "file:" + source_path.resolve().as_posix() + "?mode=ro", uri=True
        )
        source.row_factory = sqlite3.Row
        try:
            existing = {
                row["name"] for row in source.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            for table in (
                "publishing_media",
                "publication_jobs",
                "publication_events",
                "publication_delivery",
            ):
                if table not in existing:
                    continue
                columns = [
                    row["name"] for row in source.execute(
                        'PRAGMA table_info("' + table + '")'
                    ).fetchall()
                ]
                if not columns:
                    continue
                rows = source.execute('SELECT * FROM "' + table + '"').fetchall()
                copied[table] = len(rows)
                if not rows:
                    continue
                column_sql = ", ".join('"' + name + '"' for name in columns)
                placeholders = ", ".join("?" for _ in columns)
                insert_sql = (
                    'INSERT INTO "' + table + '" (' + column_sql + ') VALUES (' + placeholders + ') '
                    "ON CONFLICT DO NOTHING"
                )
                # Keep the migration compatible with every connection
                # implementation: psycopg exposes batch execution on Cursor,
                # while the shared store contract guarantees execute().
                # Migration is a one-time operation, so predictable single-row
                # writes are preferred over relying on executemany on Connection.
                for row in rows:
                    destination.execute(
                        insert_sql,
                        tuple(row[name] for name in columns),
                    )
        finally:
            source.close()

        # An empty or unrelated SQLite file is not a successful migration.
        if not copied:
            return {"migrated": 0, "rows": 0}

        # Ensure every migrated planned job has a queue row, even if the
        # source SQLite database predates the delivery-queue table.
        destination.execute(
            """INSERT INTO publication_delivery
               (job_id,status,available_at_utc,created_at,updated_at)
               SELECT job_id,'pending',COALESCE(scheduled_at_utc,created_at),created_at,updated_at
               FROM publication_jobs WHERE status='planned'
               ON CONFLICT (job_id) DO NOTHING"""
        )
        destination.execute(
            """SELECT setval(
                pg_get_serial_sequence('publication_events', 'event_id'),
                COALESCE((SELECT MAX(event_id) FROM publication_events), 1),
                EXISTS(SELECT 1 FROM publication_events)
            )"""
        )

        marker_values = (
            utc_now(),
            json.dumps(copied, ensure_ascii=False),
            "sqlite-to-neon-v1",
        )
        if marker:
            destination.execute(
                """UPDATE publishing_migrations
                   SET completed_at=?, rows_copied=?
                   WHERE migration_key=?""",
                marker_values,
            )
        else:
            destination.execute(
                """INSERT INTO publishing_migrations
                   (completed_at, rows_copied, migration_key)
                   VALUES (?, ?, ?)
                   ON CONFLICT (migration_key) DO NOTHING""",
                marker_values,
            )
    return {"migrated": 1, "rows": sum(copied.values())}

def get_migration_status(db_path: str | Path) -> dict[str, Any]:
    """Read-only comparison of the SQLite source and Neon Publishing row counts."""
    if get_database_provider() != "neon_postgresql":
        return {"provider": "sqlite", "completed": False}

    tables = (
        "publishing_media",
        "publication_jobs",
        "publication_events",
        "publication_delivery",
    )
    source_path = Path(db_path)
    source_counts: dict[str, int | None] = {table: None for table in tables}
    source_exists = source_path.is_file()
    if source_exists:
        source = sqlite3.connect(
            "file:" + source_path.resolve().as_posix() + "?mode=ro", uri=True
        )
        try:
            available = {
                row[0] for row in source.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            for table in tables:
                if table in available:
                    source_counts[table] = int(
                        source.execute('SELECT COUNT(*) FROM "' + table + '"').fetchone()[0]
                    )
                else:
                    source_counts[table] = 0
            # The migration backfills queue rows for planned jobs that had no
            # delivery row in the old SQLite database. Compare against that
            # expected post-migration count, not the pre-migration count.
            if "publication_jobs" in available:
                missing_delivery = 0
                if "publication_delivery" in available:
                    missing_delivery = int(source.execute(
                        """SELECT COUNT(*) FROM publication_jobs j
                           LEFT JOIN publication_delivery d ON d.job_id=j.job_id
                           WHERE j.status='planned' AND d.job_id IS NULL"""
                    ).fetchone()[0])
                else:
                    missing_delivery = int(source.execute(
                        "SELECT COUNT(*) FROM publication_jobs WHERE status='planned'"
                    ).fetchone()[0])
                source_counts["publication_delivery"] = (
                    int(source_counts["publication_delivery"] or 0) + missing_delivery
                )
        finally:
            source.close()

    with connect(db_path) as destination:
        marker = destination.execute(
            "SELECT completed_at, rows_copied FROM publishing_migrations "
            "WHERE migration_key=?",
            ("sqlite-to-neon-v1",),
        ).fetchone()
        destination_counts: dict[str, int] = {}
        for table in tables:
            row = destination.execute(
                'SELECT COUNT(*) AS row_count FROM "' + table + '"'
            ).fetchone()
            destination_counts[table] = int(row["row_count"])

    copied: dict[str, int] = {}
    if marker:
        try:
            copied = json.loads(marker["rows_copied"] or "{}")
        except (TypeError, ValueError):
            copied = {}

    return {
        "provider": "neon_postgresql",
        "completed": marker is not None and bool(copied),
        "marker_found": marker is not None,
        "completed_at": marker["completed_at"] if marker else None,
        "rows_copied": copied,
        "source_exists": source_exists,
        "source_counts": source_counts,
        "destination_counts": destination_counts,
    }
