"""Mirror the active Zmeelov registry into Neon for scheduled workers.

The Streamlit app keeps its editable registry in a local SQLite database. A
separate timer worker cannot read that file, so the app publishes a compact,
versioned registry snapshot to Neon. SERP history remains in the existing
Zmeelov Neon tables.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REGISTRY_KEY = "active"
REGISTRY_SCHEMA_VERSION = 1


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _connect(db_path: str | Path):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def _rows(conn: sqlite3.Connection, sql: str) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(sql).fetchall()]


def build_scheduler_registry(db_path: str | Path) -> dict[str, Any]:
    """Read the current active projects, websites, targets and assignments."""
    from .site_management import ensure_site_management_schema

    ensure_site_management_schema(db_path)
    path = Path(db_path)
    with _connect(path) as raw:
        raw.row_factory = sqlite3.Row
        businesses = _rows(raw, """
            SELECT business_id, slug, name, website, category, region,
                   is_active, created_at, updated_at
            FROM serp_businesses ORDER BY business_id
        """)
        sites = _rows(raw, """
            SELECT site_id, business_id, url, label, site_type, priority,
                   is_primary, is_active, created_at, updated_at
            FROM serp_business_sites ORDER BY site_id
        """)
        targets = _rows(raw, """
            SELECT target_id, business_id, keyword, location_name, country_code,
                   provider_region_id, search_engine, language, is_active,
                   created_at, updated_at
            FROM serp_query_targets ORDER BY target_id
        """)
        common_queries = _rows(raw, """
            SELECT target_id, created_at FROM serp_project_common_queries
            ORDER BY target_id
        """)
        site_settings = _rows(raw, """
            SELECT site_id, include_project_common, created_at, updated_at
            FROM serp_site_monitor_settings ORDER BY site_id
        """)
        assignments = _rows(raw, """
            SELECT site_id, target_id, assignment_scope, created_at
            FROM serp_site_query_assignments ORDER BY site_id, target_id, assignment_scope
        """)

    return {
        "schema_version": REGISTRY_SCHEMA_VERSION,
        "captured_at": _now(),
        "businesses": businesses,
        "sites": sites,
        "targets": targets,
        "common_queries": common_queries,
        "site_settings": site_settings,
        "assignments": assignments,
    }


def _registry_payload(db_path: str | Path) -> tuple[dict[str, Any], str]:
    payload = build_scheduler_registry(db_path)
    fingerprint_payload = {key: value for key, value in payload.items() if key != "captured_at"}
    canonical = json.dumps(
        fingerprint_payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), default=str,
    )
    return payload, hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _local_sync_hash(db_path: str | Path) -> str | None:
    with _connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS zmeelov_serp_registry_sync_state (
                registry_key TEXT PRIMARY KEY,
                payload_hash TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        row = conn.execute(
            "SELECT payload_hash FROM zmeelov_serp_registry_sync_state WHERE registry_key=?",
            (REGISTRY_KEY,),
        ).fetchone()
    return str(row[0]) if row else None


def _set_local_sync_hash(db_path: str | Path, fingerprint: str) -> None:
    with _connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS zmeelov_serp_registry_sync_state (
                registry_key TEXT PRIMARY KEY,
                payload_hash TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            INSERT INTO zmeelov_serp_registry_sync_state
                (registry_key, payload_hash, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(registry_key) DO UPDATE SET
                payload_hash=excluded.payload_hash,
                updated_at=excluded.updated_at
        """, (REGISTRY_KEY, fingerprint, _now()))


def _sync_action(local_sync_hash: str | None, local_current_hash: str,
                 remote_hash: str | None) -> str:
    """Choose a safe direction; never overwrite concurrent changes silently."""
    if remote_hash and not local_sync_hash:
        return "restore"
    if remote_hash and local_sync_hash == local_current_hash and remote_hash != local_sync_hash:
        return "restore"
    if remote_hash and local_sync_hash and local_current_hash != local_sync_hash and remote_hash != local_sync_hash:
        return "conflict"
    if remote_hash and local_current_hash == remote_hash:
        return "unchanged"
    return "push"


def _ensure_remote_registry_table(conn: Any) -> None:
    """Create the versioned registry table before either sync or worker reads it."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS zmeelov_serp_schedule_registry (
            registry_key TEXT PRIMARY KEY,
            schema_version INTEGER NOT NULL,
            payload_json TEXT NOT NULL,
            payload_hash TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)


def sync_scheduler_registry(db_path: str | Path) -> dict[str, Any]:
    """Synchronize local registry and Neon without overwriting newer remote data."""
    from publishing.store import connect, get_database_provider

    if get_database_provider() != "neon_postgresql":
        return {"status": "not_configured"}

    payload, local_current_hash = _registry_payload(db_path)
    local_sync_hash = _local_sync_hash(db_path)
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)

    with connect(db_path) as conn:
        _ensure_remote_registry_table(conn)
        existing = conn.execute(
            "SELECT schema_version, payload_json, payload_hash FROM zmeelov_serp_schedule_registry WHERE registry_key=?",
            (REGISTRY_KEY,),
        ).fetchone()

        remote_hash = str(existing["payload_hash"]) if existing else None
        action = _sync_action(local_sync_hash, local_current_hash, remote_hash)
        if action == "restore":
            try:
                remote_payload = json.loads(existing["payload_json"])
            except (TypeError, ValueError):
                raise RuntimeError("В Neon сохранён некорректный снимок реестра Змеелова.") from None
            if int(existing["schema_version"]) != REGISTRY_SCHEMA_VERSION:
                raise RuntimeError("Версия снимка реестра Змеелова не поддерживается этим приложением.")
            restore_scheduler_registry(remote_payload, db_path)
            restored_payload, restored_hash = _registry_payload(db_path)
            _set_local_sync_hash(db_path, restored_hash)
            return {
                "status": "restored_from_neon",
                "businesses": len(restored_payload["businesses"]),
                "sites": len(restored_payload["sites"]),
                "targets": len(restored_payload["targets"]),
            }
        if action == "conflict":
            return {"status": "conflict", "message": "Локальный и облачный реестры изменились одновременно."}
        if action == "unchanged":
            _set_local_sync_hash(db_path, local_current_hash)
            return {
                "status": "unchanged",
                "businesses": len(payload["businesses"]),
                "sites": len(payload["sites"]),
                "targets": len(payload["targets"]),
            }

        conn.execute("""
            INSERT INTO zmeelov_serp_schedule_registry
                (registry_key, schema_version, payload_json, payload_hash, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(registry_key) DO UPDATE SET
                schema_version=excluded.schema_version,
                payload_json=excluded.payload_json,
                payload_hash=excluded.payload_hash,
                updated_at=excluded.updated_at
        """, (REGISTRY_KEY, REGISTRY_SCHEMA_VERSION, encoded, local_current_hash, _now()))

    _set_local_sync_hash(db_path, local_current_hash)
    return {
        "status": "saved",
        "businesses": len(payload["businesses"]),
        "sites": len(payload["sites"]),
        "targets": len(payload["targets"]),
    }


def load_scheduler_registry(db_path: str | Path) -> dict[str, Any]:
    """Load the latest registry snapshot from Neon."""
    from publishing.store import connect, get_database_provider

    if get_database_provider() != "neon_postgresql":
        raise RuntimeError("Для фонового планировщика требуется DATABASE_URL с Neon PostgreSQL.")
    with connect(db_path) as conn:
        _ensure_remote_registry_table(conn)
        row = conn.execute(
            "SELECT schema_version, payload_json FROM zmeelov_serp_schedule_registry WHERE registry_key=?",
            (REGISTRY_KEY,),
        ).fetchone()
    if row is None:
        raise RuntimeError(
            "Реестр Змеелова ещё не синхронизирован с Neon. Откройте раздел «Змеелов» в AI MEDIA PRO."
        )
    try:
        payload = json.loads(row["payload_json"])
    except (TypeError, ValueError):
        raise RuntimeError("В Neon сохранён некорректный снимок реестра Змеелова.") from None
    if int(row["schema_version"]) != REGISTRY_SCHEMA_VERSION or int(payload.get("schema_version", 0)) != REGISTRY_SCHEMA_VERSION:
        raise RuntimeError("Версия снимка реестра Змеелова не поддерживается этим worker.")
    return payload


def restore_scheduler_registry(payload: dict[str, Any], db_path: str | Path) -> None:
    """Restore registry settings without deleting existing SERP history."""
    from .site_management import ensure_site_management_schema

    if int(payload.get("schema_version", 0)) != REGISTRY_SCHEMA_VERSION:
        raise ValueError("Версия снимка реестра Змеелова не поддерживается.")
    ensure_site_management_schema(db_path)
    path = Path(db_path)
    with _connect(path) as conn:
        conn.execute("PRAGMA foreign_keys=ON")

        # Keep historical snapshots and observations intact. Deactivate local
        # configuration first, then upsert the exact state from the Neon snapshot.
        conn.execute("UPDATE serp_businesses SET is_active=0")
        conn.execute("UPDATE serp_business_sites SET is_active=0")
        conn.execute("UPDATE serp_query_targets SET is_active=0")
        conn.execute("DELETE FROM serp_site_query_assignments")
        conn.execute("DELETE FROM serp_site_monitor_settings")
        conn.execute("DELETE FROM serp_project_common_queries")

        for row in payload.get("businesses", []):
            conn.execute("""
                INSERT INTO serp_businesses
                    (business_id, slug, name, website, category, region, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(business_id) DO UPDATE SET
                    slug=excluded.slug, name=excluded.name, website=excluded.website,
                    category=excluded.category, region=excluded.region,
                    is_active=excluded.is_active, created_at=excluded.created_at,
                    updated_at=excluded.updated_at
            """, (
                int(row["business_id"]), str(row["slug"]), str(row["name"]),
                str(row.get("website") or ""), str(row.get("category") or ""),
                str(row.get("region") or ""), int(row.get("is_active", 1)),
                str(row.get("created_at") or _now()), str(row.get("updated_at") or _now()),
            ))
        for row in payload.get("sites", []):
            conn.execute("""
                INSERT INTO serp_business_sites
                    (site_id, business_id, url, label, site_type, priority, is_primary,
                     is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(site_id) DO UPDATE SET
                    business_id=excluded.business_id, url=excluded.url,
                    label=excluded.label, site_type=excluded.site_type,
                    priority=excluded.priority, is_primary=excluded.is_primary,
                    is_active=excluded.is_active, created_at=excluded.created_at,
                    updated_at=excluded.updated_at
            """, (
                int(row["site_id"]), int(row["business_id"]), str(row["url"]),
                str(row.get("label") or ""), str(row.get("site_type") or "website"),
                int(row.get("priority") or 100), int(row.get("is_primary") or 0),
                int(row.get("is_active", 1)), str(row.get("created_at") or _now()),
                str(row.get("updated_at") or _now()),
            ))
        for row in payload.get("targets", []):
            conn.execute("""
                INSERT INTO serp_query_targets
                    (target_id, business_id, keyword, location_name, country_code,
                     provider_region_id, search_engine, language, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(target_id) DO UPDATE SET
                    business_id=excluded.business_id, keyword=excluded.keyword,
                    location_name=excluded.location_name, country_code=excluded.country_code,
                    provider_region_id=excluded.provider_region_id,
                    search_engine=excluded.search_engine, language=excluded.language,
                    is_active=excluded.is_active, created_at=excluded.created_at,
                    updated_at=excluded.updated_at
            """, (
                int(row["target_id"]), int(row["business_id"]), str(row["keyword"]),
                str(row["location_name"]), str(row.get("country_code") or ""),
                str(row.get("provider_region_id") or ""), str(row["search_engine"]),
                str(row.get("language") or "ru"), int(row.get("is_active", 1)),
                str(row.get("created_at") or _now()), str(row.get("updated_at") or _now()),
            ))
        for row in payload.get("common_queries", []):
            conn.execute(
                "INSERT INTO serp_project_common_queries (target_id, created_at) VALUES (?, ?)",
                (int(row["target_id"]), str(row.get("created_at") or _now())),
            )
        for row in payload.get("site_settings", []):
            conn.execute("""
                INSERT INTO serp_site_monitor_settings
                    (site_id, include_project_common, created_at, updated_at)
                VALUES (?, ?, ?, ?)
            """, (
                int(row["site_id"]), int(row.get("include_project_common", 1)),
                str(row.get("created_at") or _now()), str(row.get("updated_at") or _now()),
            ))
        for row in payload.get("assignments", []):
            conn.execute("""
                INSERT INTO serp_site_query_assignments
                    (site_id, target_id, assignment_scope, created_at)
                VALUES (?, ?, ?, ?)
            """, (
                int(row["site_id"]), int(row["target_id"]),
                str(row["assignment_scope"]), str(row.get("created_at") or _now()),
            ))
