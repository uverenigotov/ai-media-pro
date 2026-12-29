"""Persistent storage for read-only Metrica and Webmaster snapshots."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .store import _report_connect


def save_external_analytics_snapshot(
    db_path: str | Path,
    *,
    source: str,
    business_id: int,
    site_id: int | None,
    date_from: str,
    date_to: str,
    payload: dict[str, Any],
) -> str:
    """Persist one immutable external analytics snapshot."""
    clean_source = str(source or "").strip().lower()
    if clean_source not in {"metrika", "webmaster"}:
        raise ValueError("Поддерживаются только источники metrika и webmaster.")
    if int(business_id) <= 0:
        raise ValueError("Для сохранения внешней аналитики нужен ID проекта.")
    snapshot_id = uuid.uuid4().hex
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload_json = json.dumps(payload, ensure_ascii=False, default=str)
    with _report_connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS serp_external_analytics_snapshots (
                snapshot_id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                business_id INTEGER NOT NULL,
                site_id INTEGER,
                date_from TEXT NOT NULL DEFAULT '',
                date_to TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO serp_external_analytics_snapshots
                (snapshot_id, source, business_id, site_id, date_from, date_to,
                 payload_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot_id, clean_source, int(business_id),
                int(site_id) if site_id is not None else None,
                str(date_from or ""), str(date_to or ""), payload_json, created_at,
            ),
        )
    return snapshot_id

def load_external_analytics_status(
    db_path: str | Path,
    *,
    business_id: int,
    site_id: int | None = None,
) -> dict[str, dict[str, Any]]:
    """Return latest successful snapshot metadata per source for one project."""
    result: dict[str, dict[str, Any]] = {}
    where = ["business_id = ?"]
    params: list[Any] = [int(business_id)]
    if site_id is not None:
        where.append("(site_id = ? OR site_id IS NULL)")
        params.append(int(site_id))
    with _report_connect(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT source, date_from, date_to, payload_json, created_at
            FROM serp_external_analytics_snapshots
            WHERE {" AND ".join(where)}
            ORDER BY created_at DESC
            """,
            params,
        ).fetchall()
    for row in rows:
        source = str(row["source"] or "")
        if source not in {"metrika", "webmaster"} or source in result:
            continue
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except (TypeError, ValueError):
            payload = {}
        payload = payload if isinstance(payload, dict) else {}
        if source == "metrika":
            report = payload.get("report") or {}
            record_count = len(report.get("data") or [])
            detail = f"целей: {len(payload.get('goals') or [])}; строк отчёта: {record_count}"
        else:
            queries = payload.get("queries") or {}
            record_count = len(queries.get("text_indicator_to_statistics") or [])
            summary = payload.get("summary") or {}
            detail = (
                f"органических запросов: {record_count}; "
                f"страниц в поиске: {summary.get('searchable_pages_count', '—')}"
            )
        result[source] = {
            "created_at": row["created_at"],
            "date_from": row["date_from"] or "",
            "date_to": row["date_to"] or "",
            "record_count": record_count,
            "detail": detail,
        }
    return result
