from __future__ import annotations

import json
import idna
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _connect(db_path: str | Path):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def normalize_domain(value: str) -> str:
    """Return a normalized hostname from a URL or bare domain."""
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("Укажите URL или домен конкурента.")
    candidate = raw if "://" in raw else f"https://{raw}"
    try:
        parsed = urlsplit(candidate)
        raw_host = parsed.hostname or ""
        if raw_host != raw_host.strip():
            raise ValueError("Домен содержит недопустимые символы.")
        host = raw_host.rstrip(".")
        if not host or "." not in host or any(ch.isspace() for ch in host):
            raise ValueError("Не удалось определить домен. Пример: https://example.ru")
        host = idna.encode(
            host, uts46=True, transitional=False, std3_rules=True
        ).decode("ascii").lower()
    except (UnicodeError, idna.IDNAError) as exc:
        raise ValueError("Домен содержит недопустимые символы.") from exc
    except ValueError as exc:
        if str(exc) == "Не удалось определить домен. Пример: https://example.ru":
            raise
        raise ValueError("Домен содержит недопустимые символы.") from exc
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if re.fullmatch(rf"(?:{label}\.)+{label}", host) is None:
        raise ValueError("Домен содержит недопустимые символы.")
    return host[4:] if host.startswith("www.") else host


def ensure_assisted_snapshot_cache_schema(db_path: str | Path) -> None:
    """Create the standalone ChatGPT snapshot cache before any read or write."""
    with _connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS serp_assisted_snapshot_cache (
                snapshot_id TEXT PRIMARY KEY,
                business_slug TEXT NOT NULL DEFAULT '',
                query_text TEXT NOT NULL DEFAULT '',
                location_name TEXT NOT NULL DEFAULT '',
                country_code TEXT NOT NULL DEFAULT '',
                search_engine TEXT NOT NULL DEFAULT '',
                language TEXT NOT NULL DEFAULT '',
                provider TEXT NOT NULL DEFAULT 'chatgpt_assisted',
                status TEXT NOT NULL DEFAULT 'partial',
                captured_at TEXT NOT NULL,
                reliability TEXT NOT NULL DEFAULT 'unverified_assistant_observation',
                organic_count INTEGER NOT NULL DEFAULT 0,
                ad_count INTEGER NOT NULL DEFAULT 0,
                raw_snapshot_json TEXT NOT NULL DEFAULT '{}',
                metadata_json TEXT NOT NULL DEFAULT '{}',
                cached_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS serp_assisted_snapshot_cache_results (
                result_id INTEGER PRIMARY KEY AUTOINCREMENT,
                snapshot_id TEXT NOT NULL,
                result_type TEXT NOT NULL CHECK(result_type IN ('organic','ad')),
                position INTEGER,
                domain TEXT NOT NULL DEFAULT '',
                result_url TEXT NOT NULL DEFAULT '',
                result_title TEXT NOT NULL DEFAULT '',
                snippet TEXT NOT NULL DEFAULT '',
                ad_text TEXT NOT NULL DEFAULT '',
                advertiser TEXT NOT NULL DEFAULT '',
                display_url TEXT NOT NULL DEFAULT '',
                raw_json TEXT NOT NULL DEFAULT '{}',
                UNIQUE(snapshot_id, result_type, position, result_url),
                FOREIGN KEY(snapshot_id) REFERENCES serp_assisted_snapshot_cache(snapshot_id)
                    ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_serp_assisted_cache_time
                ON serp_assisted_snapshot_cache(captured_at DESC);
            """
        )


def ensure_competitor_schema(db_path: str | Path) -> None:
    from .query_registry import ensure_query_schema

    ensure_query_schema(db_path)
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS serp_competitors (
                competitor_id INTEGER PRIMARY KEY AUTOINCREMENT,
                canonical_domain TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL DEFAULT '',
                website TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS serp_competitor_observations (
                observation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_id INTEGER NOT NULL,
                competitor_id INTEGER NOT NULL,
                result_type TEXT NOT NULL CHECK(result_type IN ('organic', 'ad')),
                position INTEGER,
                page_url TEXT NOT NULL DEFAULT '',
                result_title TEXT NOT NULL DEFAULT '',
                snippet TEXT NOT NULL DEFAULT '',
                ad_text TEXT NOT NULL DEFAULT '',
                advertiser_name TEXT NOT NULL DEFAULT '',
                display_url TEXT NOT NULL DEFAULT '',
                checked_at TEXT NOT NULL,
                source TEXT NOT NULL,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                FOREIGN KEY (target_id) REFERENCES serp_query_targets(target_id),
                FOREIGN KEY (competitor_id) REFERENCES serp_competitors(competitor_id)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_competitor_obs_target_time "
            "ON serp_competitor_observations(target_id, checked_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_competitor_obs_competitor_time "
            "ON serp_competitor_observations(competitor_id, checked_at)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS serp_competitor_runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_id INTEGER NOT NULL,
                provider TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('success', 'partial', 'error')),
                organic_count INTEGER NOT NULL DEFAULT 0,
                ad_count INTEGER NOT NULL DEFAULT 0,
                checked_at TEXT NOT NULL,
                error_message TEXT NOT NULL DEFAULT '',
                metadata_json TEXT NOT NULL DEFAULT '{}',
                FOREIGN KEY (target_id) REFERENCES serp_query_targets(target_id)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_competitor_runs_target_time "
            "ON serp_competitor_runs(target_id, checked_at)"
        )
    ensure_assisted_snapshot_cache_schema(db_path)


def upsert_competitor(
    db_path: str | Path,
    *,
    website: str,
    display_name: str = "",
    category: str = "",
    notes: str = "",
    seen_at: str | None = None,
) -> int:
    ensure_competitor_schema(db_path)
    domain = normalize_domain(website)
    clean_url = str(website or "").strip()
    if "://" not in clean_url:
        clean_url = f"https://{clean_url}"
    timestamp = str(seen_at or _now()).strip()
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO serp_competitors
                (canonical_domain, display_name, website, category, notes,
                 first_seen_at, last_seen_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(canonical_domain) DO UPDATE SET
                display_name = CASE WHEN excluded.display_name <> ''
                    THEN excluded.display_name ELSE serp_competitors.display_name END,
                website = CASE WHEN excluded.website <> ''
                    THEN excluded.website ELSE serp_competitors.website END,
                category = CASE WHEN excluded.category <> ''
                    THEN excluded.category ELSE serp_competitors.category END,
                notes = CASE WHEN excluded.notes <> ''
                    THEN excluded.notes ELSE serp_competitors.notes END,
                last_seen_at = CASE WHEN excluded.last_seen_at > serp_competitors.last_seen_at
                    THEN excluded.last_seen_at ELSE serp_competitors.last_seen_at END,
                updated_at = excluded.updated_at
            """,
            (domain, str(display_name or "").strip(), clean_url,
             str(category or "").strip(), str(notes or "").strip(),
             timestamp, timestamp, timestamp, timestamp),
        )
        row = conn.execute(
            "SELECT competitor_id FROM serp_competitors WHERE canonical_domain=?",
            (domain,),
        ).fetchone()
        return int(row["competitor_id"])


def record_competitor_observation(
    db_path: str | Path,
    *,
    target_id: int,
    result_type: str,
    website: str,
    position: int | None,
    source: str,
    display_name: str = "",
    page_url: str = "",
    result_title: str = "",
    snippet: str = "",
    ad_text: str = "",
    advertiser_name: str = "",
    display_url: str = "",
    checked_at: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> int:
    kind = str(result_type or "").strip().lower()
    if kind not in {"organic", "ad"}:
        raise ValueError("Тип результата должен быть organic или ad.")
    if position is not None and (isinstance(position, bool) or int(position) < 1):
        raise ValueError("Позиция должна быть положительным целым числом или пустой.")
    source_name = str(source or "").strip()
    if not source_name:
        raise ValueError("Укажите источник наблюдения.")
    ensure_competitor_schema(db_path)
    timestamp = str(checked_at or _now()).strip()
    with _connect(db_path) as conn:
        if not conn.execute(
            "SELECT 1 FROM serp_query_targets WHERE target_id=?", (int(target_id),)
        ).fetchone():
            raise ValueError("Цель мониторинга не найдена.")
    competitor_id = upsert_competitor(
        db_path, website=website, display_name=display_name, seen_at=timestamp
    )
    payload = json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True)
    with _connect(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO serp_competitor_observations
                (target_id, competitor_id, result_type, position, page_url,
                 result_title, snippet, ad_text, advertiser_name, display_url,
                 checked_at, source, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (int(target_id), competitor_id, kind,
             int(position) if position is not None else None,
             str(page_url or "").strip(), str(result_title or "").strip(),
             str(snippet or "").strip(), str(ad_text or "").strip(),
             str(advertiser_name or "").strip(), str(display_url or "").strip(),
             timestamp, source_name, payload),
        )
        return int(cursor.lastrowid)


def list_competitors(db_path: str | Path, *, target_id: int | None = None) -> list[dict[str, Any]]:
    ensure_competitor_schema(db_path)
    params: list[Any] = [int(target_id) if target_id is not None else None,
                         int(target_id) if target_id is not None else None]
    where = ""
    if target_id is not None:
        where = "WHERE EXISTS (SELECT 1 FROM serp_competitor_observations f WHERE f.competitor_id=c.competitor_id AND f.target_id=?)"
        params.append(int(target_id))
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT c.*,
                   COUNT(o.observation_id) AS observation_count,
                   SUM(CASE WHEN o.result_type='organic' THEN 1 ELSE 0 END) AS organic_count,
                   SUM(CASE WHEN o.result_type='ad' THEN 1 ELSE 0 END) AS ad_count,
                   MAX(o.checked_at) AS last_observed_at
            FROM serp_competitors c
            LEFT JOIN serp_competitor_observations o ON o.competitor_id=c.competitor_id AND (? IS NULL OR o.target_id=?)
            {where}
            GROUP BY c.competitor_id
            ORDER BY last_observed_at DESC, c.canonical_domain
            """,
            params,
        ).fetchall()
    return [dict(row) for row in rows]


def list_competitor_observations(
    db_path: str | Path, *, target_id: int | None = None, competitor_id: int | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    ensure_competitor_schema(db_path)
    clauses: list[str] = []
    params: list[Any] = []
    if target_id is not None:
        clauses.append("o.target_id=?")
        params.append(int(target_id))
    if competitor_id is not None:
        clauses.append("o.competitor_id=?")
        params.append(int(competitor_id))
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    params.append(max(1, min(int(limit), 2000)))
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT o.*, c.canonical_domain, c.display_name,
                   t.keyword, t.location_name, t.country_code, t.search_engine
            FROM serp_competitor_observations o
            JOIN serp_competitors c ON c.competitor_id=o.competitor_id
            JOIN serp_query_targets t ON t.target_id=o.target_id
            {where}
            ORDER BY o.checked_at DESC, o.observation_id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        try:
            item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
        except (TypeError, ValueError):
            item["metadata"] = {}
        result.append(item)
    return result



def record_competitor_run(
    db_path: str | Path, *, target_id: int, provider: str, status: str,
    organic_count: int = 0, ad_count: int = 0, error_message: str = "",
    checked_at: str | None = None, metadata: dict[str, Any] | None = None,
) -> int:
    ensure_competitor_schema(db_path)
    if status not in {"success", "partial", "error"}:
        raise ValueError("Недопустимый статус запуска мониторинга.")
    timestamp = str(checked_at or _now()).strip()
    with _connect(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO serp_competitor_runs
                (target_id, provider, status, organic_count, ad_count,
                 checked_at, error_message, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (int(target_id), str(provider), status, max(0, int(organic_count)),
             max(0, int(ad_count)), timestamp, str(error_message or "")[:500],
             json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True)),
        )
        return int(cursor.lastrowid)


def list_competitor_runs(
    db_path: str | Path, *, target_id: int, limit: int = 50
) -> list[dict[str, Any]]:
    ensure_competitor_schema(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM serp_competitor_runs
            WHERE target_id=?
            ORDER BY checked_at DESC, run_id DESC LIMIT ?
            """,
            (int(target_id), max(1, min(int(limit), 200))),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        try:
            item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
        except (TypeError, ValueError):
            item["metadata"] = {}
        result.append(item)
    return result


def scan_competitor_target(db_path: str | Path, target: dict[str, Any], secrets: Any) -> dict[str, Any]:
    from time import monotonic
    from .serp_providers import fetch_target_serp
    from .snapshot_store import save_serp_snapshot, save_serp_run

    from .serp_providers import get_google_provider_name, get_yandex_provider_name
    if target.get("search_engine") == "yandex":
        yandex_provider = get_yandex_provider_name(secrets)
        provider = "xmlstock_yandex" if yandex_provider == "xmlstock" else "yandex_search_api"
    else:
        provider = f"{get_google_provider_name(secrets)}_google"
    started_at = _now()
    started_clock = monotonic()
    try:
        snapshot = fetch_target_serp(target, secrets)
        warnings = list(snapshot.get("warnings") or [])
        status = "partial" if warnings else "success"
        saved = save_serp_snapshot(
            db_path, target=target, snapshot=snapshot, provider=provider,
            status=status, started_at=started_at,
            duration_ms=int((monotonic() - started_clock) * 1000),
        )
        record_competitor_run(
            db_path, target_id=int(target["target_id"]), provider=provider,
            status=status, organic_count=saved["organic_count"], ad_count=saved["ad_count"],
            checked_at=snapshot.get("checked_at"),
            metadata={"warnings": warnings, "raw_result_count": snapshot.get("raw_result_count", 0),
                      "snapshot_id": saved["snapshot_id"], "http_status": snapshot.get("http_status")},
        )
        return {
            "status": status,
            "organic_count": saved["organic_count"],
            "ad_count": saved["ad_count"],
            "warnings": warnings,
            "snapshot_id": saved["snapshot_id"],
            "http_status": snapshot.get("http_status"),
            "local_saved": True,
            "neon_sync": saved.get("neon_sync") or {"status": "unknown"},
            "neon_run_sync": saved.get("neon_run_sync") or {"status": "unknown"},
        }
    except Exception as exc:
        message = str(exc)[:500]
        http_status = getattr(exc, "http_status", None)
        error_type = getattr(exc, "error_type", type(exc).__name__)
        finished_at = _now()
        duration_ms = int((monotonic() - started_clock) * 1000)
        record_competitor_run(
            db_path, target_id=int(target["target_id"]), provider=provider,
            status="error", error_message=message,
            metadata={"http_status": http_status, "error_type": error_type},
        )
        run_key = save_serp_run(
            db_path, target=target, provider=provider, status="error",
            started_at=started_at, finished_at=finished_at, duration_ms=duration_ms,
            http_status=http_status, error_type=error_type, error_message=message,
        )
        from .neon_history import mirror_run
        neon_sync = mirror_run(
            db_path, run_key=run_key, target=target, provider=provider, status="error",
            started_at=started_at, finished_at=finished_at, duration_ms=duration_ms,
            http_status=http_status, error_type=error_type, error_message=message,
        )
        import json
        from .snapshot_store import _connect
        with _connect(db_path) as conn:
            conn.execute("UPDATE serp_run_journal SET metadata_json=? WHERE run_key=?",
                         (json.dumps({"neon_sync": neon_sync}, ensure_ascii=False), run_key))
        raise




def scan_competitor_target_pair(
    db_path: str | Path,
    target: dict[str, Any],
    targets: list[dict[str, Any]],
    secrets: Any,
    *,
    scan_fn=None,
) -> dict[str, Any]:
    """Run one manual Google + Yandex collection for the same logical query."""
    engine = str(target.get("search_engine") or "").strip().lower()
    if engine not in {"google", "yandex"}:
        raise ValueError("Для парного сбора цель должна быть Google или Yandex.")
    identity_fields = (
        "business_id", "keyword", "location_name", "country_code",
        "provider_region_id", "language",
    )
    counterpart = next((
        row for row in targets
        if str(row.get("search_engine") or "").strip().lower() != engine
        and all(str(row.get(field) or "") == str(target.get(field) or "") for field in identity_fields)
    ), None)
    by_engine = {engine: target}
    if counterpart is not None:
        by_engine[str(counterpart.get("search_engine") or "").strip().lower()] = counterpart
    run_scan = scan_fn or scan_competitor_target
    results: dict[str, Any] = {}
    for search_engine in ("google", "yandex"):
        engine_target = by_engine.get(search_engine)
        if engine_target is None:
            results[search_engine] = {
                "status": "missing_target",
                "message": "Для этого запроса ещё не создана парная цель.",
            }
            continue
        try:
            scan_result = run_scan(db_path, engine_target, secrets)
            scan_status = str(scan_result.get("status") or "success").strip().lower()
            sync_statuses = [
                str((scan_result.get("neon_sync") or {}).get("status") or "").lower(),
                str((scan_result.get("neon_run_sync") or {}).get("status") or "").lower(),
            ]
            sync_failed = "error" in sync_statuses
            overall_status = (
                "error" if scan_status == "error"
                else "partial" if scan_status == "partial" or sync_failed
                else "success"
            )
            results[search_engine] = {
                "status": overall_status,
                "scan_status": scan_status,
                "result": scan_result,
            }
        except Exception as exc:
            results[search_engine] = {
                "status": "error",
                "message": f"{type(exc).__name__}: {exc}",
            }
    return results


def import_chatgpt_snapshot(
    db_path: str | Path, target: dict[str, Any], payload: str | dict[str, Any]
) -> dict[str, Any]:
    """Import a structured, ChatGPT-assisted SERP observation for one configured target.

    This is an assisted/manual source, not a claim that ChatGPT queried the provider's
    canonical SERP endpoint or measured a reproducible rank.
    """
    ensure_competitor_schema(db_path)
    if isinstance(payload, str):
        raw_payload = payload.lstrip("\ufeff").strip()
        # Accept a JSON object pasted either directly or inside a Markdown code fence.
        fenced = re.fullmatch(
            r"```[^\r\n]*[\r\n]+(.*?)[\r\n]*```",
            raw_payload,
            flags=re.DOTALL,
        )
        if fenced:
            raw_payload = fenced.group(1).strip()
        try:
            data = json.loads(raw_payload)
        except json.JSONDecodeError as original_error:
            # ChatGPT often wraps the JSON in a short explanation. Accept exactly
            # one complete JSON object embedded in that text; reject ambiguous input.
            decoder = json.JSONDecoder()
            candidates = []
            for offset, char in enumerate(raw_payload):
                if char != "{":
                    continue
                try:
                    candidate, end = decoder.raw_decode(raw_payload[offset:])
                except json.JSONDecodeError:
                    continue
                if isinstance(candidate, dict) and {"query", "organic"}.issubset(candidate):
                    candidates.append(candidate)
            if len(candidates) == 1:
                data = candidates[0]
            elif len(candidates) > 1:
                raise ValueError(
                    "В тексте найдено несколько JSON-объектов. Оставьте один снимок "
                    "или вставьте только JSON."
                ) from original_error
            else:
                raise ValueError(
                    f"Не удалось найти корректный JSON-объект. "
                    f"Ошибка исходного разбора: строка {original_error.lineno}, "
                    f"позиция {original_error.colno}. Вставьте объект с полями "
                    "query, location, search_engine, organic и ads."
                ) from original_error
        except TypeError as exc:
            raise ValueError("Снимок должен быть текстом JSON.") from exc
    elif isinstance(payload, dict):
        data = payload
    else:
        raise ValueError("Снимок должен быть JSON-объектом.")

    if not isinstance(data, dict):
        raise ValueError("Корневой элемент снимка должен быть JSON-объектом.")

    expected = {
        "query": str(target.get("keyword") or "").strip(),
        "location": str(target.get("location_name") or "").strip(),
        "country_code": str(target.get("country_code") or "").strip().upper(),
        "search_engine": str(target.get("search_engine") or "").strip().lower(),
    }
    supplied = {
        "query": str(data.get("query") or "").strip(),
        "location": str(data.get("location") or "").strip(),
        "country_code": str(data.get("country_code") or "").strip().upper(),
        "search_engine": str(data.get("search_engine") or "").strip().lower(),
    }
    for field, expected_value in expected.items():
        if supplied[field] and supplied[field] != expected_value:
            raise ValueError(
                f"Снимок относится к другой цели: поле «{field}» не совпадает "
                "с выбранным запросом/регионом."
            )
    if supplied["search_engine"] and supplied["search_engine"] not in {"yandex", "google"}:
        raise ValueError("Поисковая система должна быть yandex или google.")

    checked_at = str(data.get("checked_at") or _now()).strip()
    try:
        datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Дата checked_at должна быть в формате ISO 8601.") from exc

    source = "chatgpt_assisted"
    counts = {"organic": 0, "ad": 0}
    prepared: list[dict[str, Any]] = []
    for result_type, key in (("organic", "organic"), ("ad", "ads")):
        items = data.get(key) or []
        if not isinstance(items, list):
            raise ValueError(f"Поле «{key}» должно быть массивом.")
        if len(items) > 100:
            raise ValueError(f"В поле «{key}» допускается не более 100 результатов.")
        for index, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                raise ValueError(f"Элемент {index} в «{key}» должен быть объектом.")
            url = str(item.get("url") or item.get("link") or "").strip()
            if not url:
                continue
            normalize_domain(url)
            try:
                position = int(item.get("position", index))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Некорректная позиция в «{key}», элемент {index}.") from exc
            if position < 1:
                raise ValueError(f"Позиция в «{key}» должна быть положительной.")
            prepared.append({
                "result_type": result_type,
                "url": url,
                "position": position,
                "title": str(item.get("title") or "").strip(),
                "snippet": str(item.get("snippet") or item.get("description") or "").strip(),
                "advertiser": str(item.get("advertiser") or item.get("advertiser_name") or "").strip(),
                "ad_text": str(item.get("ad_text") or "").strip(),
                "display_url": str(item.get("display_url") or "").strip(),
            })
            counts[result_type] += 1

    if counts["organic"] + counts["ad"] == 0:
        raise ValueError("В снимке нет результатов с корректными URL.")

    from .snapshot_store import is_owned_site_url
    for item in prepared:
        # Keep every company-owned domain out of competitor observations, for organic and ads.
        if is_owned_site_url(
            db_path, int(target["business_id"]), item["url"],
            target_id=int(target["target_id"]),
        ):
            continue
        advertiser = item["advertiser"]
        title = item["title"]
        record_competitor_observation(
            db_path,
            target_id=int(target["target_id"]),
            result_type=item["result_type"],
            website=item["url"],
            position=item["position"],
            source=source,
            display_name=advertiser or title,
            page_url=item["url"],
            result_title=title,
            snippet=item["snippet"],
            ad_text=item["ad_text"],
            advertiser_name=advertiser,
            display_url=item["display_url"],
            checked_at=checked_at,
            metadata={
                "collection_method": "chatgpt_assisted_import",
                "search_engine": expected["search_engine"],
                "query": expected["query"],
                "location": expected["location"],
                "country_code": expected["country_code"],
                "rank_reliability": "unverified_assistant_observation",
            },
        )

    from .snapshot_store import save_assisted_serp_snapshot
    assisted_snapshot = {
        "checked_at": checked_at,
        "organic": [{
            "position": item["position"], "url": item["url"], "title": item["title"],
            "snippet": item["snippet"], "ad_text": item["ad_text"],
            "advertiser": item["advertiser"], "display_url": item["display_url"],
        } for item in prepared if item["result_type"] == "organic"],
        "ads": [{
            "position": item["position"], "url": item["url"], "title": item["title"],
            "snippet": item["snippet"], "ad_text": item["ad_text"],
            "advertiser": item["advertiser"], "display_url": item["display_url"],
        } for item in prepared if item["result_type"] == "ad"],
    }
    saved_snapshot = save_assisted_serp_snapshot(
        db_path, target=target, snapshot=assisted_snapshot, provider=source
    )

    record_competitor_run(
        db_path,
        target_id=int(target["target_id"]),
        provider=source,
        status="partial",
        organic_count=counts["organic"],
        ad_count=counts["ad"],
        checked_at=checked_at,
        metadata={
            "collection_method": "chatgpt_assisted_import",
            "search_engine": expected["search_engine"],
            "query": expected["query"],
            "location": expected["location"],
            "country_code": expected["country_code"],
            "warning": "Ассистированный снимок; не является воспроизводимым замером позиции API.",
        },
    )
    neon_sync = saved_snapshot.get("neon_sync") or {"status": "not_reported"}
    return {
        "status": "partial",
        "organic_count": counts["organic"],
        "ad_count": counts["ad"],
        "source": source,
        "snapshot_id": saved_snapshot.get("snapshot_id", ""),
        "local_saved": True,
        "neon_sync": neon_sync,
        "warning": (
            "Снимок ChatGPT сохранён как вспомогательное наблюдение, не как подтверждённая "
            "позиция SERP API."
        ),
    }

def cache_neon_assisted_snapshots(
    db_path: str | Path, snapshots: list[dict[str, Any]]
) -> dict[str, int]:
    """Cache snapshots already stored by the GPT receiver, without assigning a query target."""
    ensure_competitor_schema(db_path)
    imported = 0
    duplicates = 0
    with _connect(db_path) as conn:
        for entry in snapshots:
            target = entry.get("target") or {}
            snapshot = entry.get("snapshot") or {}
            sid = str(entry.get("snapshot_id") or "").strip()
            if not sid:
                continue
            organic = list(snapshot.get("organic") or [])
            ads = list(snapshot.get("ads") or [])
            raw_snapshot = json.dumps(snapshot, ensure_ascii=False, default=str)
            metadata = json.dumps(entry.get("metadata") or {}, ensure_ascii=False, default=str)
            cursor = conn.execute(
                """INSERT OR IGNORE INTO serp_assisted_snapshot_cache
                   (snapshot_id,business_slug,query_text,location_name,country_code,
                    search_engine,language,provider,status,captured_at,reliability,
                    organic_count,ad_count,raw_snapshot_json,metadata_json,cached_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    sid, str(target.get("business_slug") or ""),
                    str(target.get("query") or ""), str(target.get("location") or ""),
                    str(target.get("country_code") or ""), str(target.get("search_engine") or ""),
                    str(target.get("language") or ""), str(entry.get("provider") or "chatgpt_assisted"),
                    str(entry.get("status") or "partial"), str(snapshot.get("checked_at") or _now()),
                    str(entry.get("reliability") or "unverified_assistant_observation"),
                    len(organic), len(ads), raw_snapshot, metadata, _now(),
                ),
            )
            if cursor.rowcount == 0:
                duplicates += 1
                continue
            imported += 1
            for kind, items in (("organic", organic), ("ad", ads)):
                for index, item in enumerate(items, 1):
                    if not isinstance(item, dict):
                        continue
                    url = str(item.get("url") or item.get("link") or "").strip()
                    domain = ""
                    if url:
                        try:
                            domain = normalize_domain(url)
                        except ValueError:
                            domain = ""
                    try:
                        position = int(item.get("position") or index)
                    except (TypeError, ValueError):
                        position = index
                    conn.execute(
                        """INSERT OR IGNORE INTO serp_assisted_snapshot_cache_results
                           (snapshot_id,result_type,position,domain,result_url,result_title,
                            snippet,ad_text,advertiser,display_url,raw_json)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                        (sid, kind, position, domain, url, str(item.get("title") or ""),
                         str(item.get("snippet") or item.get("description") or ""),
                         str(item.get("ad_text") or ""),
                         str(item.get("advertiser") or item.get("advertiser_name") or ""),
                         str(item.get("display_url") or ""),
                         json.dumps(item, ensure_ascii=False, default=str)),
                    )
    return {"imported": imported, "duplicates": duplicates}


def list_cached_assisted_snapshots(
    db_path: str | Path, *, limit: int = 100
) -> list[dict[str, Any]]:
    ensure_competitor_schema(db_path)
    with _connect(db_path) as conn:
        headers = conn.execute(
            """SELECT * FROM serp_assisted_snapshot_cache
               ORDER BY captured_at DESC, cached_at DESC LIMIT ?""",
            (max(1, min(int(limit), 500)),),
        ).fetchall()
        output = []
        for header_row in headers:
            header = dict(header_row)
            rows = conn.execute(
                """SELECT result_type,position,domain,result_url,result_title,snippet,
                          ad_text,advertiser,display_url,raw_json
                   FROM serp_assisted_snapshot_cache_results
                   WHERE snapshot_id=? ORDER BY result_type,position""",
                (header["snapshot_id"],),
            ).fetchall()
            header["results"] = [dict(row) for row in rows]
            try:
                header["metadata"] = json.loads(header.pop("metadata_json") or "{}")
            except (TypeError, ValueError):
                header["metadata"] = {}
            try:
                header["snapshot"] = json.loads(header.pop("raw_snapshot_json") or "{}")
            except (TypeError, ValueError):
                header["snapshot"] = {}
            output.append(header)
    return output


def _configured_secret(st, key: str) -> str:
    try:
        value = st.secrets.get(key, "")
    except Exception:
        value = ""
    return str(value or os.getenv(key, ""))


def _yandex_scan_configuration(st) -> tuple[str, bool]:
    """Return the selected Yandex provider and whether its credentials are ready."""
    from .serp_providers import get_yandex_provider_name

    provider = get_yandex_provider_name(st.secrets)
    if provider == "xmlstock":
        ready = bool(
            _configured_secret(st, "XMLSTOCK_USER_ID")
            and _configured_secret(st, "XMLSTOCK_API_KEY")
        )
        return provider, ready
    # The official Yandex Search API remains opt-in and is not enabled by this UI.
    return provider, False


def render_competitor_monitor(st, db_path: str | Path) -> None:
    from .query_registry import list_query_targets

    ensure_competitor_schema(db_path)
    st.markdown("### Конкурентная разведка")
    st.caption(
        "Единая история сайтов и рекламных объявлений, обнаруженных по конкретным "
        "поисковым запросам, регионам и поисковикам."
    )
    targets = list_query_targets(db_path, include_inactive=True)
    targets = list_query_targets(db_path, include_inactive=True)
    if not targets:
        st.info("Сначала создайте поисковые цели в реестре Змеелова.")
        return
    target_ids = [row["target_id"] for row in targets]
    selected_target_id = st.selectbox(
        "Поисковый запрос для анализа",
        options=target_ids,
        format_func=lambda value: next(
            f'{row["business_name"]}: {row["keyword"]} · {row["location_name"]} · {row["search_engine"].title()}'
            for row in targets if row["target_id"] == value
        ),
        key="zmeelov_competitor_target",
    )
    selected_target = next(row for row in targets if row["target_id"] == selected_target_id)
    from .competitor_page_auditor import render_competitor_page_audit
    render_competitor_page_audit(st, db_path, selected_target)
    from .query_discovery import render_query_discovery
    render_query_discovery(st, db_path, selected_target)

    with st.expander("Аналитика сохранённых снимков — без новых SERP-запросов", expanded=False):
        st.caption(
            "Сравниваются только подтверждённые снимки провайдеров. Все домены из реестра "
            "собственных сайтов проекта исключаются из списка конкурентов, даже если "
            "конкретный сайт не назначен выбранному поисковому запросу."
        )
        if st.button("Сравнить сохранённые снимки", key=f"zmeelov_compare_snapshots_{selected_target_id}"):
            try:
                from .serp_analytics import analyze_target_snapshots
                analytics = analyze_target_snapshots(db_path, selected_target, limit=100)
                st.session_state["zmeelov_serp_analytics"] = analytics
                st.session_state["zmeelov_serp_analytics_target_id"] = selected_target_id
            except Exception as exc:
                st.error(f"Не удалось выполнить локальное сравнение: {type(exc).__name__}: {exc}")
        analytics = st.session_state.get("zmeelov_serp_analytics")
        if analytics and st.session_state.get("zmeelov_serp_analytics_target_id") == selected_target_id:
            st.markdown("**Реестр собственных доменов проекта**")
            own_registry = analytics.get("own_domain_registry") or []
            if own_registry:
                st.dataframe([
                    {"Статус": "СВОЙ САЙТ", "Домен": row.get("domain"), "URL": row.get("url"), "ID": row.get("site_id")}
                    for row in own_registry
                ], use_container_width=True, hide_index=True)
            else:
                st.warning("В реестре не найдено собственных сайтов для этого проекта. Проверьте карточки сайтов.")
            comparisons = analytics.get("comparisons") or []
            st.caption(
                f"Подтверждённых снимков: {analytics.get('provider_measured_snapshots', 0)} · "
                f"Сравнений: {len(comparisons)} · Новых SERP-запросов: 0"
            )
            if comparisons:
                latest = comparisons[-1]
                st.markdown("**Изменения собственных сайтов**")
                own_changes = latest.get("owned_sites") or []
                if own_changes:
                    st.dataframe([
                        {"Сайт": row.get("domain"), "Предыдущая позиция": row.get("old_position") or "—",
                         "Текущая позиция": row.get("new_position") or "—", "Движение": row.get("movement"),
                         "Изменение": row.get("delta") if row.get("delta") is not None else "—"}
                        for row in own_changes
                    ], use_container_width=True, hide_index=True)
                else:
                    st.caption("В реестре нет доменов для сравнения.")
                st.markdown("**Внешние сайты — кандидаты в конкуренты**")
                competitor_changes = latest.get("competitors") or []
                if competitor_changes:
                    st.dataframe([
                        {"Домен": row.get("domain"), "Предыдущая позиция": row.get("old_position") or "—",
                         "Текущая позиция": row.get("new_position") or "—", "Движение": row.get("movement"),
                         "Изменение": row.get("delta") if row.get("delta") is not None else "—"}
                        for row in competitor_changes
                    ], use_container_width=True, hide_index=True)
                else:
                    st.caption("Во внешних доменах изменений между двумя последними снимками не обнаружено.")
                coverage = latest.get("coverage") or {}
                st.info(
                    f"Пара сравнения: {latest.get('older_captured_at')} → {latest.get('newer_captured_at')}. "
                    f"Статусы: {latest.get('older_status')} → {latest.get('newer_status')}. "
                    f"Реклама: записано {coverage.get('newer_ads_recorded', 0)} объявлений; полнота охвата неизвестна."
                )
            else:
                st.caption("Нужно минимум два подтверждённых снимка одного провайдера по этому запросу.")
            classification = analytics.get("event_classification") or {}
            factual_changes = classification.get("factual_changes") or []
            collection_issues = classification.get("collection_issues") or []
            st.markdown("**Фактические изменения и проблемы получения данных**")
            if factual_changes:
                st.dataframe([{
                    "Класс": row.get("event_type"),
                    "Объект": row.get("subject"),
                    "Было": row.get("old_position") if row.get("old_position") is not None else "—",
                    "Стало": row.get("new_position") if row.get("new_position") is not None else "—",
                    "Старый снимок": row.get("older_snapshot_id"),
                    "Новый снимок": row.get("newer_snapshot_id"),
                } for row in factual_changes], use_container_width=True, hide_index=True)
            elif classification.get("comparison_note"):
                st.caption(classification["comparison_note"])
            else:
                st.caption("Фактических изменений между сопоставимыми снимками не обнаружено.")
            if collection_issues:
                st.warning("Найдены проблемы или неполнота сбора. Они не считаются изменениями позиций.")
                st.dataframe([{
                    "Дата": row.get("checked_at"),
                    "Тип": row.get("event_type"),
                    "Источник": row.get("provider"),
                    "HTTP": row.get("http_status") or "—",
                    "Ошибка": row.get("error_type") or row.get("reason") or "—",
                    "Предупреждения": "; ".join(map(str, row.get("warnings") or [])),
                } for row in collection_issues], use_container_width=True, hide_index=True)
            else:
                st.caption("В журнале нет частичных или ошибочных сборов по выбранной цели.")
        else:
            st.caption("Нажмите кнопку, чтобы сравнить уже сохранённые данные. Сбор поисковой выдачи не запускается.")

    engine = str(selected_target.get("search_engine") or "").lower()

    paired_target_exists = any(
        row["target_id"] != selected_target_id
        and str(row.get("search_engine") or "").lower() != engine
        and all(
            str(row.get(field) or "") == str(selected_target.get(field) or "")
            for field in ("business_id", "keyword", "location_name", "country_code",
                          "provider_region_id", "language")
        )
        for row in targets
    )
    st.markdown("#### Парный сбор Google + Яндекс")
    if paired_target_exists:
        st.caption(
            "Одна ручная команда выполняет отдельный запрос к каждому настроенному источнику. "
            "Истории поисковиков остаются раздельными; автоматических запусков нет."
        )
        if st.button(
            "Снять снимки Google и Яндекса",
            key=f"zmeelov_dual_serp_scan_{selected_target_id}",
        ):
            with st.spinner("Собираем Google и Яндекс независимо..."):
                paired_results = scan_competitor_target_pair(
                    db_path, selected_target, targets, st.secrets
                )
            st.session_state["zmeelov_dual_serp_notice"] = paired_results
            st.session_state["zmeelov_dual_serp_notice_target_id"] = selected_target_id
            st.rerun()
    else:
        st.warning(
            "Для этого запроса пока нет парной цели второго поисковика. "
            "Обычный сбор выбранного поисковика ниже остаётся доступен."
        )

    paired_notice = st.session_state.get("zmeelov_dual_serp_notice")
    if paired_notice and st.session_state.get("zmeelov_dual_serp_notice_target_id") == selected_target_id:
        for search_engine in ("google", "yandex"):
            item = paired_notice.get(search_engine) or {}
            if item.get("status") == "missing_target":
                st.warning(f"{search_engine.title()}: {item.get('message')}")
                continue
            if item.get("status") == "error":
                st.error(f"{search_engine.title()}: сбор не выполнен — {item.get('message', 'ошибка')}")
                continue

            result = item.get("result") or {}
            counts = (
                f"органика {result.get('organic_count', 0)}, "
                f"реклама {result.get('ad_count', 0)}"
            )
            if item.get("status") == "partial":
                st.warning(f"{search_engine.title()}: частичный результат — {counts}.")
            else:
                st.success(f"{search_engine.title()}: сбор завершён — {counts}.")

            warnings = result.get("warnings") or []
            if warnings:
                st.caption(f"{search_engine.title()}: предупреждения — {'; '.join(map(str, warnings))}")

            if not result.get("local_saved", True):
                st.warning(f"{search_engine.title()}: локальное сохранение не подтверждено.")

            for sync_key, sync_label in (
                ("neon_sync", "снимок"),
                ("neon_run_sync", "журнал запуска"),
            ):
                sync = result.get(sync_key) or {}
                sync_status = str(sync.get("status") or "unknown").lower()
                if sync_status == "error":
                    st.error(
                        f"{search_engine.title()}: Neon — {sync_label} не синхронизирован: "
                        f"{sync.get('reason') or 'ошибка синхронизации'}"
                    )
                elif sync_status == "not_configured":
                    st.caption(f"{search_engine.title()}: Neon — {sync_label}: не настроен.")
                elif sync_status == "saved":
                    st.caption(f"{search_engine.title()}: Neon — {sync_label}: синхронизирован.")
                else:
                    st.caption(f"{search_engine.title()}: Neon — {sync_label}: {sync_status}.")

    if engine == "yandex":
        st.markdown("#### Снимок Яндекса через XMLstock")
        st.caption("Сервис: [XMLstock](https://xmlstock.com/)")
        try:
            yandex_provider, yandex_ready = _yandex_scan_configuration(st)
            can_scan = yandex_provider == "xmlstock" and yandex_ready
            if can_scan:
                st.info("Источник: XMLstock Yandex Live. Нажатие кнопки выполняет один реальный API-запрос к Яндексу.")
                st.caption(
                    f'Запрос: «{selected_target.get("keyword") or ""}» · '
                    f'Регион: {selected_target.get("location_name") or "не указан"}. '
                    "Результат записывается в историю Змеелова и синхронизируется с Neon."
                )
            else:
                st.warning(
                    "XMLstock не активен. Проверьте YANDEX_SERP_PROVIDER=xmlstock, "
                    "XMLSTOCK_USER_ID и XMLSTOCK_API_KEY в Streamlit Secrets."
                )
        except Exception as exc:
            st.error(str(exc))
            can_scan = False

        if st.button(
            "Снять снимок Яндекса через XMLstock",
            key=f"zmeelov_fetch_chatgpt_snapshots_{selected_target_id}",
            disabled=not can_scan,
            type="primary",
        ):
            try:
                with st.spinner("Получаем реальную выдачу Яндекса через XMLstock..."):
                    result = scan_competitor_target(db_path, selected_target, st.secrets)
                snapshot_text = (
                    f"Получено результатов: органика — {result['organic_count']}, "
                    f"реклама — {result['ad_count']}."
                )
                snapshot_sync = result.get("neon_sync") or {}
                run_sync = result.get("neon_run_sync") or {}
                if snapshot_sync.get("status") == "saved" and run_sync.get("status") == "saved":
                    notice = {
                        "kind": "success",
                        "text": "Реальный снимок XMLstock сохранён в локальную историю и Neon. " + snapshot_text,
                    }
                else:
                    reasons = [
                        str(item.get("reason") or item.get("status") or "не подтверждено")
                        for item in (snapshot_sync, run_sync)
                        if item.get("status") != "saved"
                    ]
                    notice = {
                        "kind": "warning",
                        "text": (
                            "XMLstock вернул результаты, локальная запись выполнена, "
                            "но синхронизация с Neon не подтверждена. "
                            + snapshot_text + " Neon: " + "; ".join(reasons or ["статус неизвестен"])
                        ),
                    }
                if result.get("warnings"):
                    notice["text"] += " Предупреждения: " + "; ".join(result["warnings"])
                st.session_state["zmeelov_yandex_scan_notice"] = notice
            except Exception as exc:
                st.session_state["zmeelov_yandex_scan_notice"] = {
                    "kind": "error",
                    "text": f"Снимок XMLstock не сохранён: {type(exc).__name__}: {exc}",
                }
            st.rerun()

        scan_notice = st.session_state.get("zmeelov_yandex_scan_notice")
        if scan_notice:
            if scan_notice.get("kind") == "success":
                st.success(scan_notice.get("text") or "")
            elif scan_notice.get("kind") == "warning":
                st.warning(scan_notice.get("text") or "")
            else:
                st.error(scan_notice.get("text") or "")
    else:
        from .serp_providers import get_google_provider_name
        try:
            google_provider = get_google_provider_name(st.secrets)
            if google_provider == "xmlstock":
                google_key_names = ("XMLSTOCK_USER_ID", "XMLSTOCK_API_KEY")
                google_label = "XMLstock Google XML"
            elif google_provider == "serper":
                google_key_names = ("SERPER_API_KEY",)
                google_label = "Serper"
            else:
                google_key_names = ("SERPAPI_API_KEY",)
                google_label = "SerpApi"
            google_ready = all(bool(_configured_secret(st, key_name)) for key_name in google_key_names)
            google_key_display = ", ".join(google_key_names)
        except Exception as exc:
            google_provider = "serper"
            google_key_names = ("SERPER_API_KEY",)
            google_key_display = "SERPER_API_KEY"
            google_label = "Google SERP"
            google_ready = False
            st.error(str(exc))
        if google_provider == "xmlstock":
            st.info(
                "Источник: XMLstock Google XML. Запросы тарифицируются по условиям XMLstock; "
                "автоматический сбор ограничен общим дневным бюджетом XMLstock."
            )
        else:
            st.info(
                f"Источник: {google_label}. Используем только настроенную квоту выбранного провайдера. "
                "Автоматического перехода на другой сервис или ключ нет."
            )
        st.caption(f"Данные доступа {google_label} ({google_key_display}): " + ("настроены" if google_ready else "не настроены"))
        can_scan = google_ready
        if st.button(
            "Снять реальный снимок Google сейчас",
            key=f"zmeelov_live_scan_{selected_target_id}",
            disabled=not can_scan,
        ):
            try:
                result = scan_competitor_target(db_path, selected_target, st.secrets)
                st.success(
                    f"Снимок сохранён: органика — {result['organic_count']}, "
                    f"реклама — {result['ad_count']}."
                )
                for warning in result.get("warnings", []):
                    st.warning(warning)
                st.rerun()
            except Exception as exc:
                st.error(str(exc))
        if not can_scan:
            st.caption("Google-сбор не активен: добавьте указанные данные доступа выбранного провайдера в Streamlit Secrets.")


    with st.expander("Архив старых снимков ChatGPT", expanded=False):
        st.caption(
            "Старый импорт сохранён для совместимости: он читает уже записанные в Neon "
            "снимки chatgpt_assisted и не запускает GPT или API."
        )
        st.markdown("#### Импорт снимков из ChatGPT")
        st.caption(
            "Кнопка ниже только читает Neon и не запускает ChatGPT или GPT Action. "
            "Снимок отправляет настроенное действие из отдельного пользовательского GPT. "
            "Выбранная цель мониторинга не влияет на импорт: запрос, регион и поисковик "
            "берутся из самого снимка."
        )
        if st.button("Импортировать архивные снимки ChatGPT", key="zmeelov_fetch_chatgpt_snapshots"):
            try:
                from .neon_history import load_neon_assisted_snapshots
                remote = load_neon_assisted_snapshots(db_path, limit=500)
                if not remote.get("available"):
                    st.session_state["zmeelov_chatgpt_import_notice"] = {
                        "kind": "info",
                        "text": remote.get("reason") or "Neon не настроен. Подключите базу данных.",
                    }
                elif remote.get("error"):
                    st.session_state["zmeelov_chatgpt_import_notice"] = {
                        "kind": "error",
                        "text": f"Не удалось прочитать снимки из Neon: {remote['error']}",
                    }
                else:
                    remote_snapshots = remote.get("snapshots") or []
                    counts = cache_neon_assisted_snapshots(db_path, remote_snapshots)
                    if not remote_snapshots:
                        st.session_state["zmeelov_chatgpt_import_notice"] = {
                            "kind": "info",
                            "text": (
                                "Neon доступен, но в нём пока нет снимков от GPT Action (0). "
                                "Ничего не импортировано. Сначала отдельный пользовательский GPT "
                                "должен вызвать действие saveSerpSnapshot и получить ответ об успешной записи."
                            ),
                        }
                    else:
                        st.session_state["zmeelov_chatgpt_import_notice"] = {
                            "kind": "success",
                            "text": (
                                f"В Neon найдено снимков: {len(remote_snapshots)}. "
                                f"Новых в локальной истории: {counts['imported']}. "
                                f"Уже были: {counts['duplicates']}."
                            ),
                        }
            except Exception as exc:
                st.session_state["zmeelov_chatgpt_import_notice"] = {
                    "kind": "error",
                    "text": (
                        "Не удалось получить снимки из Neon. "
                        f"Причина: {type(exc).__name__}: {exc}"
                    ),
                }
    
        import_notice = st.session_state.get("zmeelov_chatgpt_import_notice")
        if import_notice:
            notice_kind = import_notice.get("kind")
            notice_text = import_notice.get("text") or ""
            if notice_kind == "success":
                st.success(notice_text)
            elif notice_kind == "error":
                st.error(notice_text)
            else:
                st.info(notice_text)
    
        cached_snapshots = list_cached_assisted_snapshots(db_path, limit=100)
        if cached_snapshots:
            st.markdown("#### Полученные снимки ChatGPT")
            st.dataframe(
                [{
                    "Дата": row["captured_at"],
                    "Запрос": row["query_text"] or "—",
                    "Регион": row["location_name"] or "—",
                    "Поиск": (row["search_engine"] or "—").title(),
                    "Органика": row["organic_count"],
                    "Реклама": row["ad_count"],
                    "Источник": (row.get("metadata") or {}).get("source", {}).get("name") or row["provider"],
                    "Достоверность": row["reliability"],
                    "ID": row["snapshot_id"][:12],
                } for row in cached_snapshots],
                use_container_width=True, hide_index=True,
            )
            with st.expander("Результаты последнего импортированного снимка"):
                latest = cached_snapshots[0]
                st.caption(
                    f"{latest['query_text'] or 'Запрос не указан'} · "
                    f"{latest['location_name'] or 'Регион не указан'} · "
                    f"{latest['search_engine'] or 'Поисковик не указан'} · "
                    f"{latest['captured_at']}"
                )
                st.dataframe(
                    [{
                        "Тип": "Реклама" if item["result_type"] == "ad" else "Органика",
                        "Позиция": item["position"] or "—",
                        "Домен": item["domain"] or "—",
                        "Заголовок": item["result_title"],
                        "URL": item["result_url"],
                        "Описание": item["ad_text"] or item["snippet"],
                    } for item in latest["results"]],
                    use_container_width=True, hide_index=True,
                )
        else:
            st.caption(
                "Локальная история пока пуста. Импорт читает уже отправленные в Neon снимки "
                "и сам по себе не запускает GPT Action."
            )
    
    
    with st.expander("Добавить наблюдение / проверить структуру вручную"):
        st.caption("Используйте для тестовой записи или переноса уже полученного снимка выдачи.")
        with st.form("zmeelov_competitor_observation_form"):
            result_type = st.selectbox(
                "Тип результата", options=["organic", "ad"],
                format_func=lambda value: "Органическая выдача" if value == "organic" else "Реклама",
            )
            website = st.text_input("Сайт конкурента", placeholder="https://example.ru")
            display_name = st.text_input("Название конкурента / рекламодателя")
            position = st.number_input("Позиция в соответствующем блоке", min_value=1, max_value=1000, value=1)
            page_url = st.text_input("URL найденной страницы")
            title = st.text_input("Заголовок результата / объявления")
            snippet = st.text_area("Описание в органической выдаче", height=80)
            ad_text = st.text_area("Текст рекламного объявления", height=80)
            source = st.text_input("Источник снимка", value="manual_import")
            submitted = st.form_submit_button("Сохранить наблюдение")
        if submitted:
            try:
                record_competitor_observation(
                    db_path, target_id=selected_target_id, result_type=result_type,
                    website=website, display_name=display_name, position=int(position),
                    page_url=page_url, result_title=title, snippet=snippet,
                    ad_text=ad_text, advertiser_name=display_name,
                    source=source,
                )
                st.success("Наблюдение сохранено в истории конкурента.")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
    from .snapshot_store import list_all_owned_sites
    owned_domains = [
        site.get("domain", "")
        for site in list_all_owned_sites(db_path, int(selected_target["business_id"]))
        if site.get("domain")
    ]

    def is_registered_owned_domain(row):
        try:
            domain = normalize_domain(row.get("canonical_domain") or row.get("website") or "")
        except ValueError:
            return False
        return any(
            domain == own_domain or domain.endswith("." + own_domain)
            for own_domain in owned_domains
        )

    competitors = [
        row for row in list_competitors(db_path, target_id=selected_target_id)
        if not is_registered_owned_domain(row)
    ]
    st.markdown("#### Обнаруженные конкуренты")
    if competitors:
        st.dataframe(
            [{
                "Конкурент": row["display_name"] or row["canonical_domain"],
                "Домен": row["canonical_domain"],
                "Органических появлений": row["organic_count"] or 0,
                "Рекламных появлений": row["ad_count"] or 0,
                "Всего наблюдений": row["observation_count"],
                "Последнее обнаружение": row["last_observed_at"] or "—",
            } for row in competitors],
            use_container_width=True, hide_index=True,
        )
    else:
        st.info("По выбранному запросу наблюдений пока нет.")
    runs = list_competitor_runs(db_path, target_id=selected_target_id)
    st.markdown("#### Запуски мониторинга")
    if runs:
        st.dataframe(
            [{
                "Дата": row["checked_at"],
                "Источник": row["provider"],
                "Статус": row["status"],
                "Органика": row["organic_count"],
                "Реклама": row["ad_count"],
                "Ошибка": row["error_message"],
            } for row in runs],
            use_container_width=True, hide_index=True,
        )
    from .snapshot_store import list_serp_run_journal, list_serp_snapshots, list_owned_site_observations
    journal = list_serp_run_journal(db_path, selected_target_id)
    st.markdown("#### Полный журнал запусков")
    if journal:
        st.dataframe([{"Начало":r["started_at"],"Статус":r["status"],"HTTP":r["http_status"] or "—",
          "Источник":r["provider"],"Органика":r["organic_count"],"Реклама":r["ad_count"],
          "Время, мс":r["duration_ms"],"Тип ошибки":r["error_type"],"Причина":r["error_message"],
          "Neon":(r.get("metadata") or {}).get("snapshot_sync",{}).get("status")
            or (r.get("metadata") or {}).get("neon_sync",{}).get("status") or "—"}
          for r in journal],use_container_width=True,hide_index=True)
    else: st.caption("Журнал появится после следующего запуска сканирования.")
    snapshots=list_serp_snapshots(db_path,selected_target_id)
    st.markdown("#### Паспорта SERP-снимков")
    if snapshots:
        st.dataframe([{"Снимок":r["snapshot_id"][:12],"Дата":r["captured_at"],"Запрос":r["query_text"],
          "Регион":r["location_name"],"Поиск":r["search_engine"],"Источник":r["provider"],
          "HTTP":r["http_status"] or "—","Органика":r["organic_count"],"Реклама":r["ad_count"],
          "Достоверность":r["reliability"]} for r in snapshots],use_container_width=True,hide_index=True)
        with st.expander("Результаты последнего снимка"):
            st.dataframe([{"Тип":r["result_type"],"Позиция":r["position"],"Домен":r["domain"],
              "Сайт компании":"Да" if r["is_owned"] else "Нет","Заголовок":r["result_title"],
              "URL":r["result_url"],"Текст":r["ad_text"] or r["snippet"]} for r in snapshots[0]["results"]],
              use_container_width=True,hide_index=True)
    own=[r for r in list_owned_site_observations(db_path) if int(r["target_id"])==int(selected_target_id)]
    st.markdown("#### Позиции собственных сайтов")
    if own:
        st.dataframe([{"Сайт":r["site_label"] or r["site_url"],"Запрос":r["keyword"],"Позиция":r["position"],
          "Дата":r["checked_at"],"Поиск":r["search_engine"],"Страница":r["page_url"]} for r in own],
          use_container_width=True,hide_index=True)
    else: st.caption("Собственные сайты пока не обнаружены в органической выдаче по выбранному запросу.")

    observations = [row for row in list_competitor_observations(db_path, target_id=selected_target_id) if not is_registered_owned_domain(row)]
    st.markdown("#### История выдачи и рекламных объявлений")
    if observations:
        st.dataframe(
            [{
                "Дата": row["checked_at"],
                "Тип": "Реклама" if row["result_type"] == "ad" else "Органика",
                "Позиция": row["position"] or "—",
                "Конкурент": row["display_name"] or row["canonical_domain"],
                "Домен": row["canonical_domain"],
                "Заголовок": row["result_title"],
                "URL страницы": row["page_url"],
                "Текст рекламы": row["ad_text"],
                "Источник": row["source"],
            } for row in observations],
            use_container_width=True, hide_index=True,
        )
    else:
        st.caption("История будет заполняться после импорта или автоматического сбора снимков выдачи.")