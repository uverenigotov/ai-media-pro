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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REGISTRY_KEY = "active"
REGISTRY_SCHEMA_VERSION = 1


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _rows(conn: sqlite3.Connection, sql: str) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(sql).fetchall()]


def build_scheduler_registry(db_path: str | Path) -> dict[str, Any]:
    """Read the current active projects, websites, targets and assignments."""
    from .site_management import ensure_site_management_schema

    ensure_site_management_schema(db_path)
    path = Path(db_path)
    with sqlite3.connect(path) as raw:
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
    with sqlite3.connect(db_path) as conn:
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
    with sqlite3.connect(db_path) as conn:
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

            # If local schema migrations introduced targets absent from the
            # remote snapshot, publish the merged registry now. Marking that
            # merged hash as merely "restored" would make the next sync restore
            # the stale remote snapshot again instead of pushing the additions.
            merged = restored_hash != remote_hash
            if merged:
                restored_encoded = json.dumps(
                    restored_payload, ensure_ascii=False,
                    separators=(",", ":"), default=str,
                )
                conn.execute("""
                    INSERT INTO zmeelov_serp_schedule_registry
                        (registry_key, schema_version, payload_json, payload_hash, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(registry_key) DO UPDATE SET
                        schema_version=excluded.schema_version,
                        payload_json=excluded.payload_json,
                        payload_hash=excluded.payload_hash,
                        updated_at=excluded.updated_at
                """, (
                    REGISTRY_KEY, REGISTRY_SCHEMA_VERSION,
                    restored_encoded, restored_hash, _now(),
                ))
            _set_local_sync_hash(db_path, restored_hash)
            return {
                "status": "merged_and_saved" if merged else "restored_from_neon",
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
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")

        # Keep locally seeded or newly added targets that are not present in the
        # older cloud snapshot. Their numeric IDs may overlap remote IDs, so
        # preserve their natural keys and reinsert them after the remote rows.
        local_business_slugs = {
            int(row["business_id"]): str(row["slug"])
            for row in conn.execute("SELECT business_id, slug FROM serp_businesses")
        }
        remote_business_slugs = {
            int(row["business_id"]): str(row["slug"])
            for row in payload.get("businesses", [])
        }
        remote_target_keys = {
            (
                remote_business_slugs.get(int(row["business_id"]), ""),
                str(row["keyword"]), str(row["location_name"]),
                str(row.get("country_code") or ""),
                str(row.get("provider_region_id") or ""),
                str(row["search_engine"]), str(row.get("language") or "ru"),
            )
            for row in payload.get("targets", [])
        }
        local_only_targets = []
        for row in conn.execute("""
            SELECT t.*, EXISTS(
                SELECT 1 FROM serp_project_common_queries c
                WHERE c.target_id=t.target_id
            ) AS is_project_common
            FROM serp_query_targets t
        """).fetchall():
            key = (
                local_business_slugs.get(int(row["business_id"]), ""),
                str(row["keyword"]), str(row["location_name"]),
                str(row["country_code"] or ""),
                str(row["provider_region_id"] or ""),
                str(row["search_engine"]), str(row["language"] or "ru"),
            )
            if key[0] and key not in remote_target_keys:
                local_only_targets.append({
                    "business_slug": key[0],
                    "keyword": key[1],
                    "location_name": key[2],
                    "country_code": key[3],
                    "provider_region_id": key[4],
                    "search_engine": key[5],
                    "language": key[6],
                    "is_active": int(row["is_active"]),
                    "is_project_common": int(row["is_project_common"]),
                    "created_at": str(row["created_at"] or _now()),
                    "updated_at": str(row["updated_at"] or _now()),
                })

        # Keep historical snapshots and observations intact. Deactivate local
        # configuration first, then upsert the exact state from the Neon snapshot.
        conn.execute("UPDATE serp_businesses SET is_active=0")
        conn.execute("UPDATE serp_business_sites SET is_active=0")
        conn.execute("UPDATE serp_query_targets SET is_active=0")
        conn.execute("DELETE FROM serp_site_query_assignments")
        conn.execute("DELETE FROM serp_site_monitor_settings")
        conn.execute("DELETE FROM serp_project_common_queries")

        # Restore businesses by their stable slug, not by remote numeric IDs.
        # Local SQLite may already contain the same business with a different ID.
        restored_business_ids: dict[str, int] = {}
        for row in payload.get("businesses", []):
            slug = str(row["slug"])
            conn.execute("""
                INSERT INTO serp_businesses
                    (slug, name, website, category, region, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    name=excluded.name, website=excluded.website,
                    category=excluded.category, region=excluded.region,
                    is_active=excluded.is_active, updated_at=excluded.updated_at
            """, (
                slug, str(row["name"]), str(row.get("website") or ""),
                str(row.get("category") or ""), str(row.get("region") or ""),
                int(row.get("is_active", 1)),
                str(row.get("created_at") or _now()),
                str(row.get("updated_at") or _now()),
            ))
            local_business = conn.execute(
                "SELECT business_id FROM serp_businesses WHERE slug=?", (slug,)
            ).fetchone()
            restored_business_ids[slug] = int(local_business["business_id"])

        # Site IDs are local implementation details. Restore by the unique
        # (business_id, url) key and translate every remote site reference.
        remote_site_id_map: dict[int, int] = {}
        for row in payload.get("sites", []):
            remote_slug = remote_business_slugs.get(int(row["business_id"]), "")
            local_business_id = restored_business_ids.get(remote_slug)
            if local_business_id is None:
                continue
            url = str(row["url"])
            conn.execute("""
                INSERT INTO serp_business_sites
                    (business_id, url, label, site_type, priority, is_primary,
                     is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(business_id, url) DO UPDATE SET
                    label=excluded.label, site_type=excluded.site_type,
                    priority=excluded.priority, is_primary=excluded.is_primary,
                    is_active=excluded.is_active, updated_at=excluded.updated_at
            """, (
                local_business_id, url, str(row.get("label") or ""),
                str(row.get("site_type") or "website"),
                int(row.get("priority") or 100), int(row.get("is_primary") or 0),
                int(row.get("is_active", 1)),
                str(row.get("created_at") or _now()),
                str(row.get("updated_at") or _now()),
            ))
            local_site = conn.execute(
                "SELECT site_id FROM serp_business_sites WHERE business_id=? AND url=?",
                (local_business_id, url),
            ).fetchone()
            remote_site_id_map[int(row["site_id"])] = int(local_site["site_id"])

        # Neon and local SQLite may assign different numeric IDs to the same
        # natural target key. Restore by the UNIQUE key, then translate every
        # remote target reference to the local ID actually stored in SQLite.
        remote_target_id_map: dict[int, int] = {}
        for row in payload.get("targets", []):
            remote_target_id = int(row["target_id"])
            remote_slug = remote_business_slugs.get(int(row["business_id"]), "")
            business_id = restored_business_ids.get(remote_slug)
            if business_id is None:
                continue
            natural_key = (
                business_id, str(row["keyword"]), str(row["location_name"]),
                str(row.get("country_code") or ""),
                str(row.get("provider_region_id") or ""),
                str(row["search_engine"]), str(row.get("language") or "ru"),
            )
            existing_target = conn.execute("""
                SELECT target_id FROM serp_query_targets
                WHERE business_id=? AND keyword=? AND location_name=?
                  AND country_code=? AND provider_region_id=?
                  AND search_engine=? AND language=?
            """, natural_key).fetchone()
            values = (
                int(row.get("is_active", 1)),
                str(row.get("created_at") or _now()),
                str(row.get("updated_at") or _now()),
            )
            if existing_target:
                local_target_id = int(existing_target["target_id"])
                conn.execute("""
                    UPDATE serp_query_targets
                    SET is_active=?, created_at=?, updated_at=?
                    WHERE target_id=?
                """, (*values, local_target_id))
            else:
                cursor = conn.execute("""
                    INSERT INTO serp_query_targets
                        (business_id, keyword, location_name, country_code,
                         provider_region_id, search_engine, language, is_active,
                         created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (*natural_key, *values))
                local_target_id = int(cursor.lastrowid)
            remote_target_id_map[remote_target_id] = local_target_id

        for row in payload.get("common_queries", []):
            local_target_id = remote_target_id_map.get(int(row["target_id"]))
            if local_target_id is None:
                continue
            conn.execute(
                "INSERT OR IGNORE INTO serp_project_common_queries (target_id, created_at) VALUES (?, ?)",
                (local_target_id, str(row.get("created_at") or _now())),
            )
        for row in payload.get("site_settings", []):
            local_site_id = remote_site_id_map.get(int(row["site_id"]))
            if local_site_id is None:
                continue
            conn.execute("""
                INSERT INTO serp_site_monitor_settings
                    (site_id, include_project_common, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(site_id) DO UPDATE SET
                    include_project_common=excluded.include_project_common,
                    updated_at=excluded.updated_at
            """, (
                local_site_id, int(row.get("include_project_common", 1)),
                str(row.get("created_at") or _now()), str(row.get("updated_at") or _now()),
            ))
        # Re-add local-only targets by their natural key, never by a stale
        # numeric ID that may have been reused in the cloud snapshot.
        restored_business_ids = {
            str(row["slug"]): int(row["business_id"])
            for row in conn.execute("SELECT business_id, slug FROM serp_businesses")
        }
        for row in local_only_targets:
            business_id = restored_business_ids.get(row["business_slug"])
            if business_id is None:
                continue
            conn.execute("""
                INSERT OR IGNORE INTO serp_query_targets
                    (business_id, keyword, location_name, country_code,
                     provider_region_id, search_engine, language, is_active,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                business_id, row["keyword"], row["location_name"],
                row["country_code"], row["provider_region_id"],
                row["search_engine"], row["language"], row["is_active"],
                row["created_at"], row["updated_at"],
            ))
            target = conn.execute("""
                SELECT target_id FROM serp_query_targets
                WHERE business_id=? AND keyword=? AND location_name=?
                  AND country_code=? AND provider_region_id=?
                  AND search_engine=? AND language=?
            """, (
                business_id, row["keyword"], row["location_name"],
                row["country_code"], row["provider_region_id"],
                row["search_engine"], row["language"],
            )).fetchone()
            if target:
                # The earlier bulk deactivation also touched these preserved
                # local-only rows. Restore their captured active state explicitly.
                conn.execute(
                    "UPDATE serp_query_targets SET is_active=?, updated_at=? WHERE target_id=?",
                    (row["is_active"], row["updated_at"], int(target["target_id"])),
                )
                if row["is_project_common"]:
                    conn.execute(
                        "INSERT OR IGNORE INTO serp_project_common_queries (target_id, created_at) VALUES (?, ?)",
                        (int(target["target_id"]), _now()),
                    )

        for row in payload.get("assignments", []):
            local_site_id = remote_site_id_map.get(int(row["site_id"]))
            local_target_id = remote_target_id_map.get(int(row["target_id"]))
            if local_site_id is None or local_target_id is None:
                continue
            conn.execute("""
                INSERT OR IGNORE INTO serp_site_query_assignments
                    (site_id, target_id, assignment_scope, created_at)
                VALUES (?, ?, ?, ?)
            """, (
                local_site_id, local_target_id,
                str(row["assignment_scope"]), str(row.get("created_at") or _now()),
            ))

    # Rebuild assignments for preserved project-common targets. This remains
    # local-only and performs no SERP provider requests.
    from .site_management import sync_project_common_targets
    sync_project_common_targets(db_path)
