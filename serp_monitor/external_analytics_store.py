"""Persistent storage for read-only Metrica and Webmaster snapshots."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone, timedelta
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



def _webmaster_api_block_key(
    business_id: int,
    site_id: int | None,
    domain: str,
) -> str:
    clean_domain = str(domain or "").strip().lower().removeprefix("www.")
    return f"{int(business_id)}:{int(site_id) if site_id is not None else 0}:{clean_domain}"


def save_webmaster_api_block(
    db_path: str | Path,
    *,
    business_id: int,
    site_id: int | None,
    domain: str,
    host_id: str = "",
    reason: str = "",
    cooldown_days: int = 30,
) -> None:
    """Persist a cooldown after Yandex denies analytics for an unverified host."""
    if int(business_id) <= 0 or not str(domain or "").strip():
        raise ValueError("Для блокировки запросов Вебмастера нужны проект и домен.")
    if not 1 <= int(cooldown_days) <= 365:
        raise ValueError("Пауза запросов Вебмастера должна составлять от 1 до 365 дней.")
    now = datetime.now(timezone.utc)
    created_at = now.isoformat(timespec="seconds")
    blocked_until = (now + timedelta(days=int(cooldown_days))).isoformat(timespec="seconds")
    block_key = _webmaster_api_block_key(business_id, site_id, domain)
    with _report_connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS serp_webmaster_api_blocks (
                block_key TEXT PRIMARY KEY,
                business_id INTEGER NOT NULL,
                site_id INTEGER,
                domain TEXT NOT NULL,
                host_id TEXT NOT NULL DEFAULT '',
                reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                blocked_until TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO serp_webmaster_api_blocks
                (block_key, business_id, site_id, domain, host_id, reason, created_at, blocked_until)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(block_key) DO UPDATE SET
                host_id = excluded.host_id,
                reason = excluded.reason,
                created_at = excluded.created_at,
                blocked_until = excluded.blocked_until
            """,
            (
                block_key, int(business_id),
                int(site_id) if site_id is not None else None,
                str(domain).strip().lower(), str(host_id or ""),
                str(reason or "")[:500], created_at, blocked_until,
            ),
        )


def load_webmaster_api_block(
    db_path: str | Path,
    *,
    business_id: int,
    site_id: int | None,
    domain: str,
) -> dict[str, Any] | None:
    """Return an active Webmaster API cooldown for one project/site/domain."""
    if int(business_id) <= 0 or not str(domain or "").strip():
        return None
    block_key = _webmaster_api_block_key(business_id, site_id, domain)
    with _report_connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS serp_webmaster_api_blocks (
                block_key TEXT PRIMARY KEY,
                business_id INTEGER NOT NULL,
                site_id INTEGER,
                domain TEXT NOT NULL,
                host_id TEXT NOT NULL DEFAULT '',
                reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                blocked_until TEXT NOT NULL
            )
            """
        )
        row = conn.execute(
            """
            SELECT host_id, reason, created_at, blocked_until
            FROM serp_webmaster_api_blocks
            WHERE block_key = ?
            """,
            (block_key,),
        ).fetchone()
    if not row:
        return None
    try:
        blocked_until = datetime.fromisoformat(str(row["blocked_until"]))
        if blocked_until.tzinfo is None:
            blocked_until = blocked_until.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None
    if datetime.now(timezone.utc) >= blocked_until:
        return None
    return {
        "host_id": row["host_id"],
        "reason": row["reason"],
        "created_at": row["created_at"],
        "blocked_until": row["blocked_until"],
    }
