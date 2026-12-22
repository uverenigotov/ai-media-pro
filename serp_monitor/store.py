"""Persistent, isolated Zmeelov report history on the configured AI MEDIA PRO database.

Uses the existing SQLite/Neon connection adapter without changing Publishing
schemas or behavior. Only report metadata and read-only statistics are stored.
"""
from __future__ import annotations

import json
import traceback
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable

from publishing.store import _PostgresConnection, connect


def _report_connect(db_path: str | Path):
    """Normalize legacy raw psycopg connections to the shared adapter API.

    A raw psycopg Connection has execute() and cursor(), but no executemany().
    Wrap that legacy object so qmark SQL and batch writes use the supported
    cursor API. SQLite and current adapters are returned unchanged.
    """
    connection = connect(db_path)
    if not callable(getattr(connection, "executemany", None)) and callable(
        getattr(connection, "cursor", None)
    ):
        return _PostgresConnection(connection)
    return connection


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_report_schema(db_path: str | Path) -> None:
    with _report_connect(db_path) as conn:
        row_id = (
            "BIGSERIAL PRIMARY KEY"
            if getattr(conn, "is_postgres", False)
            else "INTEGER PRIMARY KEY AUTOINCREMENT"
        )
        conn.executescript(
            f"""
            CREATE TABLE IF NOT EXISTS serp_report_snapshots (
                snapshot_id TEXT PRIMARY KEY,
                report_name TEXT NOT NULL,
                date_from TEXT NOT NULL,
                date_to TEXT NOT NULL,
                campaign_filter TEXT NOT NULL DEFAULT '[]',
                request_id TEXT NOT NULL DEFAULT '',
                rows_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS serp_report_rows (
                row_id {row_id},
                snapshot_id TEXT NOT NULL,
                report_date TEXT NOT NULL DEFAULT '',
                campaign_id TEXT NOT NULL DEFAULT '',
                campaign_name TEXT NOT NULL DEFAULT '',
                impressions INTEGER,
                clicks INTEGER,
                cost NUMERIC(18, 6),
                ctr NUMERIC(18, 6),
                avg_cpc NUMERIC(18, 6),
                raw_json TEXT NOT NULL DEFAULT '{{}}',
                FOREIGN KEY(snapshot_id) REFERENCES serp_report_snapshots(snapshot_id)
                    ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_serp_report_snapshots_created
                ON serp_report_snapshots(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_serp_report_rows_snapshot
                ON serp_report_rows(snapshot_id);
            CREATE INDEX IF NOT EXISTS idx_serp_report_rows_campaign_date
                ON serp_report_rows(campaign_id, report_date);
            """
        )


def _number(value: Any, *, integer: bool = False) -> int | str | None:
    if value is None or str(value).strip() in {"", "--", "-"}:
        return None
    try:
        number = Decimal("".join(str(value).split()).replace(",", "."))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not number.is_finite():
        return None
    if integer:
        return int(number)
    # Keep monetary and rate values decimal-safe for PostgreSQL NUMERIC.
    return format(number, "f")


def save_report_snapshot(
    db_path: str | Path,
    *,
    date_from: str,
    date_to: str,
    rows: Iterable[dict[str, Any]],
    report_name: str,
    campaign_ids: Iterable[str] | None = None,
    request_id: str | None = None,
) -> str:
    """Persist one successful report as an immutable snapshot."""
    clean_rows = [dict(item) for item in rows if isinstance(item, dict)]
    snapshot_id = uuid.uuid4().hex
    created_at = _now()
    campaign_filter = json.dumps(
        list(dict.fromkeys(str(item) for item in (campaign_ids or []))),
        ensure_ascii=False,
    )
    ensure_report_schema(db_path)
    with _report_connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO serp_report_snapshots
                (snapshot_id, report_name, date_from, date_to, campaign_filter,
                 request_id, rows_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot_id, str(report_name), str(date_from), str(date_to),
                campaign_filter, str(request_id or ""), len(clean_rows), created_at,
            ),
        )
        if clean_rows:
            insert_sql = """
                INSERT INTO serp_report_rows
                    (snapshot_id, report_date, campaign_id, campaign_name,
                     impressions, clicks, cost, ctr, avg_cpc, raw_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """
            # Use the adapter's single-row execute API. This avoids depending
            # on executemany being exposed by a raw psycopg Connection.
            for row in clean_rows:
                conn.execute(
                    insert_sql,
                    (
                        snapshot_id,
                        str(row.get("Date") or ""),
                        str(row.get("CampaignId") or ""),
                        str(row.get("CampaignName") or ""),
                        _number(row.get("Impressions"), integer=True),
                        _number(row.get("Clicks"), integer=True),
                        _number(row.get("Cost")),
                        _number(row.get("Ctr")),
                        _number(row.get("AvgCpc")),
                        json.dumps(row, ensure_ascii=False, default=str),
                    ),
                )
    return snapshot_id


def list_report_snapshots(
    db_path: str | Path,
    *,
    limit: int = 20,
) -> list[dict[str, Any]]:
    ensure_report_schema(db_path)
    safe_limit = max(1, min(int(limit), 100))
    with _report_connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT snapshot_id, report_name, date_from, date_to,
                   campaign_filter, request_id, rows_count, created_at
            FROM serp_report_snapshots
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        try:
            item["campaign_ids"] = json.loads(item.pop("campaign_filter") or "[]")
        except (TypeError, ValueError):
            item["campaign_ids"] = []
        result.append(item)
    return result


def get_report_snapshot_rows(
    db_path: str | Path,
    snapshot_id: str,
) -> list[dict[str, Any]]:
    ensure_report_schema(db_path)
    with _report_connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT report_date, campaign_id, campaign_name, impressions,
                   clicks, cost, ctr, avg_cpc, raw_json
            FROM serp_report_rows
            WHERE snapshot_id = ?
            ORDER BY report_date, campaign_id
            """,
            (str(snapshot_id),),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        try:
            item["raw_data"] = json.loads(item.pop("raw_json") or "{}")
        except (TypeError, ValueError):
            item["raw_data"] = {}
        result.append(item)
    return result


class StorageDiagnosticError(RuntimeError):
    """Safe diagnostic failure that never includes connection details."""

    pass


def _safe_storage_error(stage: str, exc: Exception) -> str:
    """Describe the failing operation without values or connection data.

    The short source trace is intentionally limited to file basenames,
    line numbers and function names. It helps distinguish stale deployed code
    from the current module without exposing secrets or absolute paths.
    """
    detail = type(exc).__name__
    if isinstance(exc, AttributeError):
        attribute = getattr(exc, "name", None)
        target = getattr(exc, "obj", None)
        target_type = type(target).__name__ if target is not None else "unknown"
        if attribute:
            detail += f": отсутствует атрибут {attribute!r} у объекта типа {target_type}"

    frames = traceback.extract_tb(exc.__traceback__) if exc.__traceback__ else []
    if frames:
        source_trace = " → ".join(
            f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}"
            for frame in frames[-4:]
        )
        detail += f". Код: {source_trace}"
    return f"Этап: {stage}. {detail}"


def test_report_storage(db_path: str | Path) -> dict[str, Any]:
    """Verify configured DB connection and report write/read/delete round-trip.

    Uses a uniquely named diagnostic snapshot and removes it immediately.
    No Yandex API calls or campaign changes are performed.
    """
    from publishing.store import test_database_connection, get_database_provider

    stage = "проверка соединения"
    snapshot_id = None
    cleanup_ok = True
    try:
        connection = test_database_connection(db_path)
        stage = "создание диагностического снимка"
        test_row = {
            "Date": "2000-01-01",
            "CampaignId": "__AI_MEDIA_PRO_STORAGE_TEST__",
            "CampaignName": "AI MEDIA PRO storage diagnostic",
            "Impressions": 1,
            "Clicks": 1,
            "Cost": "0.01",
            "Ctr": "100",
            "AvgCpc": "0.01",
        }
        snapshot_id = save_report_snapshot(
            db_path,
            date_from="2000-01-01",
            date_to="2000-01-01",
            rows=[test_row],
            report_name="__AI_MEDIA_PRO_STORAGE_DIAGNOSTIC__",
            campaign_ids=["__AI_MEDIA_PRO_STORAGE_TEST__"],
            request_id="local-diagnostic-only",
        )
        stage = "чтение диагностического снимка"
        saved_rows = get_report_snapshot_rows(db_path, snapshot_id)
        if len(saved_rows) != 1:
            raise RuntimeError("Diagnostic snapshot row count mismatch")
        if saved_rows[0].get("raw_data", {}).get("CampaignId") != test_row["CampaignId"]:
            raise RuntimeError("Diagnostic snapshot read-back mismatch")
        history = list_report_snapshots(db_path, limit=100)
        if not any(item.get("snapshot_id") == snapshot_id for item in history):
            raise RuntimeError("Diagnostic snapshot is missing from report history")
    except Exception as exc:
        from publishing.store import DatabaseConnectionError
        if isinstance(exc, DatabaseConnectionError):
            raise
        raise StorageDiagnosticError(_safe_storage_error(stage, exc)) from exc
    finally:
        if snapshot_id:
            try:
                with _report_connect(db_path) as conn:
                    conn.execute(
                        "DELETE FROM serp_report_rows WHERE snapshot_id = ?",
                        (snapshot_id,),
                    )
                    conn.execute(
                        "DELETE FROM serp_report_snapshots WHERE snapshot_id = ?",
                        (snapshot_id,),
                    )
            except Exception as exc:
                cleanup_ok = False
                cleanup_error = _safe_storage_error("удаление диагностической записи", exc)

    if not cleanup_ok:
        raise StorageDiagnosticError(
            f"{cleanup_error}. Проверьте историю: диагностическая запись могла остаться."
        )
    provider = connection.get("provider") if isinstance(connection, dict) else None
    return {
        "provider": provider or get_database_provider(),
        "connection": "ok",
        "write_read": "ok",
        "cleanup": "ok",
    }
