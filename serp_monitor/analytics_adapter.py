"""Read-only adapters that join existing Zmeelov stores for AI Dispatcher.

No schema creation, writes, provider requests, campaign mutations, or paid APIs.
The local Zmeelov registry is read through SQLite mode=ro. Report snapshots use
a read-only transaction when the configured report store is Neon PostgreSQL.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

from .ai_dispatcher import AnalysisContext, AnalysisResult, analyze_dataset


def _dict_rows(cursor: Any) -> list[dict[str, Any]]:
    return [dict(row) for row in cursor.fetchall()]


@contextmanager
def _registry_connection(db_path: str | Path) -> Iterator[sqlite3.Connection | None]:
    path = Path(db_path)
    if not path.is_file():
        yield None
        return
    uri = f"file:{path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _read_registry_options(db_path: str | Path) -> dict[str, list[dict[str, Any]]]:
    result = {"businesses": [], "targets": [], "sites": [], "assignments": []}
    with _registry_connection(db_path) as conn:
        if conn is None:
            return result
        queries = {
            "businesses": """
                SELECT business_id, slug, name, category, region, is_active
                FROM serp_businesses ORDER BY name COLLATE NOCASE
            """,
            "targets": """
                SELECT t.target_id, t.business_id, t.keyword, t.location_name,
                       t.country_code, t.search_engine, t.language, t.is_active,
                       b.name AS business_name
                FROM serp_query_targets t
                JOIN serp_businesses b ON b.business_id=t.business_id
                ORDER BY b.name COLLATE NOCASE, t.location_name, t.keyword, t.search_engine
            """,
            "sites": """
                SELECT s.site_id, s.business_id, s.url, s.label, s.is_primary,
                       b.name AS business_name
                FROM serp_business_sites s
                JOIN serp_businesses b ON b.business_id=s.business_id
                WHERE s.is_active=1
                ORDER BY b.name COLLATE NOCASE, s.priority, s.site_id
            """,
            "assignments": """
                SELECT campaign_id, business_id, campaign_name
                FROM serp_campaign_assignments
            """,
        }
        for key, sql in queries.items():
            try:
                result[key] = _dict_rows(conn.execute(sql))
            except sqlite3.OperationalError:
                result[key] = []
    return result


def load_analytics_options(db_path: str | Path) -> dict[str, list[dict[str, Any]]]:
    """Return project/query/site selectors without initializing any schema."""
    return _read_registry_options(db_path)


def _json_object(value: Any) -> dict[str, Any]:
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _domain(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    parsed = urlsplit(raw if "://" in raw else f"https://{raw}")
    host = (parsed.hostname or "").lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def _date_clause(column: str, date_from: str | None, date_to: str | None) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if date_from:
        clauses.append(f"substr({column}, 1, 10) >= ?")
        params.append(str(date_from))
    if date_to:
        clauses.append(f"substr({column}, 1, 10) <= ?")
        params.append(str(date_to))
    return (" AND ".join(clauses), params)


def _load_registry_rows(
    db_path: str | Path,
    *,
    business_id: int | None,
    target_id: int | None,
    site_id: int | None,
    keyword: str | None,
    region: str | None,
    search_engine: str | None,
    date_from: str | None,
    date_to: str | None,
    limit: int,
) -> dict[str, Any]:
    sources: dict[str, Any] = {
        "serp_rows": [], "audit_rows": [], "competitor_rows": [],
        "snapshot_headers": [], "snapshot_results": [], "owned_site_rows": [], "run_journal": [],
        "business": None, "target": None, "site": None,
        "campaign_ids": [], "source_errors": [],
    }
    options = _read_registry_options(db_path)
    if business_id is not None:
        sources["business"] = next((x for x in options["businesses"] if int(x["business_id"]) == int(business_id)), None)
    if target_id is not None:
        sources["target"] = next((x for x in options["targets"] if int(x["target_id"]) == int(target_id)), None)
    if site_id is not None:
        sources["site"] = next((x for x in options["sites"] if int(x["site_id"]) == int(site_id)), None)

    campaign_ids = [
        str(x["campaign_id"]) for x in options["assignments"]
        if business_id is None or int(x["business_id"]) == int(business_id)
    ]
    sources["campaign_ids"] = campaign_ids

    with _registry_connection(db_path) as conn:
        if conn is None:
            sources["source_errors"].append("Локальное хранилище Змеелова не найдено.")
            return sources

        where: list[str] = []
        params: list[Any] = []
        if business_id is not None:
            where.append("t.business_id=?")
            params.append(int(business_id))
        if target_id is not None:
            where.append("t.target_id=?")
            params.append(int(target_id))
        if keyword:
            where.append("t.keyword=?")
            params.append(str(keyword))
        if region:
            where.append("t.location_name=?")
            params.append(str(region))
        if search_engine:
            where.append("t.search_engine=?")
            params.append(str(search_engine).lower())
        date_sql, date_params = _date_clause("s.checked_at", date_from, date_to)
        if date_sql:
            where.append(date_sql)
            params.extend(date_params)
        where_sql = "WHERE " + " AND ".join(where) if where else ""
        try:
            rows = conn.execute(
                f"""
                SELECT s.snapshot_id, s.target_id, s.checked_at, s.position,
                       s.result_url AS url, s.result_title, s.source, s.metadata_json,
                       t.business_id, t.keyword, t.location_name AS region,
                       t.country_code, t.search_engine, t.language,
                       b.name AS business_name
                FROM serp_position_snapshots s
                JOIN serp_query_targets t ON t.target_id=s.target_id
                JOIN serp_businesses b ON b.business_id=t.business_id
                {where_sql}
                ORDER BY s.checked_at DESC, s.snapshot_id DESC
                LIMIT ?
                """,
                params + [max(1, min(int(limit), 10000))],
            ).fetchall()
            for raw in rows:
                row = dict(raw)
                metadata = _json_object(row.pop("metadata_json", "{}"))
                row["rank_reliability"] = metadata.get("rank_reliability", "")
                row["is_owned"] = bool(metadata.get("is_owned", False))
                row["site_id"] = metadata.get("site_id")
                row["metadata"] = metadata
                if site_id is not None:
                    selected_site = sources["site"] or {}
                    selected_domain = _domain(selected_site.get("url", ""))
                    if selected_domain and _domain(row.get("url", "")) != selected_domain:
                        continue
                sources["serp_rows"].append(row)
        except sqlite3.OperationalError as exc:
            sources["source_errors"].append(f"SERP: {type(exc).__name__}")

        # Read the complete snapshot envelope and owned-site history when present.
        # Older installations without these additive tables remain compatible.
        try:
            snapshot_where = ["1=1"]
            snapshot_params: list[Any] = []
            if business_id is not None:
                snapshot_where.append("t.business_id=?"); snapshot_params.append(int(business_id))
            if target_id is not None:
                snapshot_where.append("h.target_id=?"); snapshot_params.append(int(target_id))
            if keyword:
                snapshot_where.append("t.keyword=?"); snapshot_params.append(str(keyword))
            if region:
                snapshot_where.append("t.location_name=?"); snapshot_params.append(str(region))
            if search_engine:
                snapshot_where.append("t.search_engine=?"); snapshot_params.append(str(search_engine).lower())
            snapshot_date_sql, snapshot_date_params = _date_clause("h.captured_at", date_from, date_to)
            if snapshot_date_sql:
                snapshot_where.append(snapshot_date_sql); snapshot_params.extend(snapshot_date_params)
            headers = conn.execute(
                f"""SELECT h.* FROM serp_snapshot_headers h
                    JOIN serp_query_targets t ON t.target_id=h.target_id
                    WHERE {" AND ".join(snapshot_where)}
                    ORDER BY h.captured_at DESC LIMIT ?""",
                snapshot_params + [max(1, min(int(limit), 5000))],
            ).fetchall()
            sources["snapshot_headers"] = [dict(row) for row in headers]
            if headers:
                ids = [str(row["snapshot_id"]) for row in headers]
                placeholders = ",".join("?" for _ in ids)
                rows = conn.execute(
                    f"""SELECT r.*, h.target_id, h.captured_at, h.provider, h.reliability,
                               t.business_id, t.keyword, t.location_name AS region, t.search_engine
                        FROM serp_snapshot_results r
                        JOIN serp_snapshot_headers h ON h.snapshot_id=r.snapshot_id
                        JOIN serp_query_targets t ON t.target_id=h.target_id
                        WHERE r.snapshot_id IN ({placeholders})
                        ORDER BY h.captured_at DESC, r.result_type, r.position""",
                    ids,
                ).fetchall()
                sources["snapshot_results"] = [dict(row) for row in rows]
            owned_where = "WHERE 1=1"
            owned_params: list[Any] = []
            if business_id is not None:
                owned_where += " AND o.business_id=?"; owned_params.append(int(business_id))
            if target_id is not None:
                owned_where += " AND o.target_id=?"; owned_params.append(int(target_id))
            owned_date_sql, owned_date_params = _date_clause("o.checked_at", date_from, date_to)
            if owned_date_sql:
                owned_where += " AND " + owned_date_sql; owned_params.extend(owned_date_params)
            owned_rows = conn.execute(
                f"""SELECT o.*, s.url AS site_url, s.label AS site_label, b.name AS business_name,
                           t.keyword, t.location_name AS region, t.search_engine
                    FROM serp_owned_site_observations o
                    JOIN serp_business_sites s ON s.site_id=o.site_id
                    JOIN serp_businesses b ON b.business_id=o.business_id
                    JOIN serp_query_targets t ON t.target_id=o.target_id
                    {owned_where} ORDER BY o.checked_at DESC LIMIT ?""",
                owned_params + [max(1, min(int(limit), 5000))],
            ).fetchall()
            sources["owned_site_rows"] = [dict(row) for row in owned_rows]
            run_where = "WHERE 1=1"
            run_params: list[Any] = []
            if target_id is not None:
                run_where += " AND target_id=?"; run_params.append(int(target_id))
            if business_id is not None:
                run_where += " AND target_id IN (SELECT target_id FROM serp_query_targets WHERE business_id=?)"
                run_params.append(int(business_id))
            if keyword:
                run_where += " AND query_text=?"; run_params.append(str(keyword))
            if region:
                run_where += " AND location_name=?"; run_params.append(str(region))
            if search_engine:
                run_where += " AND search_engine=?"; run_params.append(str(search_engine).lower())
            run_date_sql, run_date_params = _date_clause("started_at", date_from, date_to)
            if run_date_sql:
                run_where += " AND " + run_date_sql; run_params.extend(run_date_params)
            run_rows = conn.execute(
                f"SELECT * FROM serp_run_journal {run_where} ORDER BY started_at DESC LIMIT ?",
                run_params + [max(1, min(int(limit), 5000))],
            ).fetchall()
            sources["run_journal"] = [dict(row) for row in run_rows]
        except sqlite3.OperationalError as exc:
            # One missing additive table should not hide legacy SERP data.
            sources["source_errors"].append(f"Полные SERP-снимки: {type(exc).__name__}")

        audit_where: list[str] = []
        audit_params: list[Any] = []
        if business_id is not None:
            audit_where.append("p.business_id=?")
            audit_params.append(int(business_id))
        if site_id is not None:
            audit_where.append("p.site_id=?")
            audit_params.append(int(site_id))
        audit_date_sql, audit_date_params = _date_clause("p.checked_at", date_from, date_to)
        if audit_date_sql:
            audit_where.append(audit_date_sql)
            audit_params.extend(audit_date_params)
        audit_sql = "WHERE " + " AND ".join(audit_where) if audit_where else ""
        try:
            audit_rows = conn.execute(
                f"""
                SELECT p.audit_id, p.run_id, p.site_id, p.business_id, p.url,
                       p.status, p.http_status, p.relevance_score, p.report_json,
                       p.checked_at, b.name AS business_name
                FROM serp_site_audit_pages p
                JOIN serp_businesses b ON b.business_id=p.business_id
                {audit_sql}
                ORDER BY p.checked_at DESC, p.audit_id DESC
                LIMIT ?
                """,
                audit_params + [max(1, min(int(limit), 5000))],
            ).fetchall()
            for raw in audit_rows:
                row = dict(raw)
                report = _json_object(row.pop("report_json", "{}"))
                recommendations = report.get("recommendations") or []
                issues = list(recommendations) if isinstance(recommendations, list) else []
                if row.get("status") != "ok":
                    issues.append(f"Статус проверки: {row.get('status')}")
                if row.get("http_status") and int(row["http_status"]) >= 400:
                    issues.append(f"HTTP {row['http_status']}")
                row["issues"] = issues
                row["recommendations"] = recommendations
                row["relevance_score"] = report.get("relevance", {}).get("score", row.get("relevance_score"))
                sources["audit_rows"].append(row)
        except sqlite3.OperationalError as exc:
            sources["source_errors"].append(f"Аудит сайтов: {type(exc).__name__}")

        competitor_where: list[str] = []
        competitor_params: list[Any] = []
        if business_id is not None:
            competitor_where.append("t.business_id=?")
            competitor_params.append(int(business_id))
        if target_id is not None:
            competitor_where.append("o.target_id=?")
            competitor_params.append(int(target_id))
        if keyword:
            competitor_where.append("t.keyword=?")
            competitor_params.append(str(keyword))
        if region:
            competitor_where.append("t.location_name=?")
            competitor_params.append(str(region))
        if search_engine:
            competitor_where.append("t.search_engine=?")
            competitor_params.append(str(search_engine).lower())
        comp_date_sql, comp_date_params = _date_clause("o.checked_at", date_from, date_to)
        if comp_date_sql:
            competitor_where.append(comp_date_sql)
            competitor_params.extend(comp_date_params)
        competitor_sql = "WHERE " + " AND ".join(competitor_where) if competitor_where else ""
        try:
            competitor_rows = conn.execute(
                f"""
                SELECT o.observation_id, o.target_id, o.result_type, o.position,
                       o.page_url, o.result_title, o.checked_at, o.source,
                       o.metadata_json, c.canonical_domain, c.display_name, t.keyword,
                       t.location_name AS region, t.search_engine, t.business_id
                FROM serp_competitor_observations o
                JOIN serp_competitors c ON c.competitor_id=o.competitor_id
                JOIN serp_query_targets t ON t.target_id=o.target_id
                {competitor_sql}
                ORDER BY o.checked_at DESC, o.observation_id DESC
                LIMIT ?
                """,
                competitor_params + [max(1, min(int(limit), 10000))],
            ).fetchall()
            for raw in competitor_rows:
                row = dict(raw)
                metadata = _json_object(row.pop("metadata_json", "{}"))
                row["metadata"] = metadata
                row["rank_reliability"] = metadata.get("rank_reliability", "")
                row["collection_method"] = metadata.get("collection_method", "")
                sources["competitor_rows"].append(row)
        except sqlite3.OperationalError as exc:
            sources["source_errors"].append(f"Конкуренты: {type(exc).__name__}")

    # Neon is the shared archive when DATABASE_URL is configured. Local SQLite
    # remains the fallback and continues to own the editable project registry.
    selected_business = sources.get("business")
    if selected_business is None and sources.get("target"):
        selected_business = next(
            (item for item in options["businesses"]
             if int(item["business_id"]) == int(sources["target"]["business_id"])),
            None,
        )
    try:
        from .neon_history import load_neon_serp_sources
        neon = load_neon_serp_sources(
            db_path,
            business_slug=(selected_business or {}).get("slug"),
            keyword=keyword, region=region, search_engine=search_engine,
            site_url=(sources.get("site") or {}).get("url"),
            date_from=date_from, date_to=date_to, limit=limit,
        )
        if neon.get("error"):
            sources["source_errors"].append(neon["error"])
        if neon.get("has_data"):
            legacy_assisted = [
                row for row in sources["competitor_rows"]
                if "chatgpt" in str(row.get("source") or "").lower()
                or "unverified_assistant" in str(row.get("rank_reliability") or "").lower()
            ]
            neon_competitors = list(neon.get("competitor_rows") or [])
            existing_keys = {
                (str(row.get("source") or ""), str(row.get("page_url") or ""),
                 str(row.get("checked_at") or ""))
                for row in neon_competitors
            }
            neon_competitors.extend(
                row for row in legacy_assisted
                if (str(row.get("source") or ""), str(row.get("page_url") or ""),
                    str(row.get("checked_at") or "")) not in existing_keys
            )
            sources["serp_rows"] = list(neon.get("serp_rows") or [])
            sources["competitor_rows"] = neon_competitors
            sources["snapshot_headers"] = list(neon.get("snapshot_headers") or [])
            sources["snapshot_results"] = list(neon.get("snapshot_results") or [])
            sources["owned_site_rows"] = list(neon.get("owned_site_rows") or [])
            sources["run_journal"] = list(neon.get("run_journal") or [])
            sources["serp_storage"] = "neon_postgresql"
        else:
            sources["serp_storage"] = "sqlite_local"
    except Exception as exc:
        sources["source_errors"].append(f"Neon SERP: {type(exc).__name__}")
        sources["serp_storage"] = "sqlite_local"

    return sources


@contextmanager
def _report_connection(db_path: str | Path) -> Iterator[Any]:
    from publishing.store import connect, get_database_provider

    if get_database_provider() == "neon_postgresql":
        with connect(db_path) as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            yield conn
        return

    path = Path(db_path)
    if not path.is_file():
        yield None
        return
    uri = f"file:{path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _load_direct_rows(
    db_path: str | Path,
    *,
    campaign_ids: list[str],
    business_id: int | None,
    keyword: str | None,
    date_from: str | None,
    date_to: str | None,
    limit: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Return campaign totals or keyword-level search-query rows, never both."""
    direct_rows: list[dict[str, Any]] = []
    search_query_rows: list[dict[str, Any]] = []
    errors: list[str] = []
    if business_id is not None and not campaign_ids:
        return direct_rows, search_query_rows, errors
    try:
        with _report_connection(db_path) as conn:
            if conn is None:
                return direct_rows, search_query_rows, errors
            where = ["s.date_from <= ?", "s.date_to >= ?"]
            params: list[Any] = [date_to or "9999-12-31", date_from or "0001-01-01"]
            if campaign_ids:
                placeholders = ",".join("?" for _ in campaign_ids)
                where.append(f"r.campaign_id IN ({placeholders})")
                params.extend(campaign_ids)
            if keyword:
                # Bind the LIKE pattern instead of embedding '%' in a parameterized
                # query. Psycopg treats '%' as a placeholder marker when parameters
                # are supplied, while SQLite accepts the literal form.
                where.append("s.report_name LIKE ?")
                params.append("%SearchQueries%")
                where.append("LOWER(COALESCE(r.raw_json, '')) LIKE ?")
                params.append(f"%{str(keyword).lower()}%")
            else:
                where.append("s.report_name NOT LIKE ?")
                params.append("%SearchQueries%")
            rows = conn.execute(
                f"""
                SELECT s.snapshot_id, s.report_name, s.date_from, s.date_to,
                       s.created_at, r.report_date, r.campaign_id, r.campaign_name,
                       r.impressions, r.clicks, r.cost, r.ctr, r.avg_cpc, r.raw_json
                FROM serp_report_snapshots s
                JOIN serp_report_rows r ON r.snapshot_id=s.snapshot_id
                WHERE {' AND '.join(where)}
                ORDER BY s.created_at DESC, r.report_date DESC
                LIMIT ?
                """,
                params + [max(1, min(int(limit), 10000))],
            ).fetchall()
            for raw in rows:
                row = dict(raw)
                raw_data = _json_object(row.pop("raw_json", "{}"))
                row.update(raw_data)
                row["raw_data"] = raw_data
                if keyword:
                    query_text = str(raw_data.get("Query") or "").lower()
                    if str(keyword).lower() not in query_text:
                        continue
                    search_query_rows.append(row)
                else:
                    direct_rows.append(row)
    except Exception as exc:
        errors.append(f"Отчёты Директа: {type(exc).__name__}")
    return direct_rows, search_query_rows, errors


def collect_analytics_sources(
    db_path: str | Path,
    *,
    business_id: int | None = None,
    target_id: int | None = None,
    site_id: int | None = None,
    keyword: str | None = None,
    region: str | None = None,
    search_engine: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 2000,
) -> dict[str, Any]:
    """Collect a consistent, bounded snapshot from existing stores using SELECT only."""
    data = _load_registry_rows(
        db_path, business_id=business_id, target_id=target_id, site_id=site_id,
        keyword=keyword, region=region, search_engine=search_engine,
        date_from=date_from, date_to=date_to, limit=limit,
    )
    direct_rows, search_query_rows, report_errors = _load_direct_rows(
        db_path, campaign_ids=data["campaign_ids"], business_id=business_id,
        keyword=keyword, date_from=date_from, date_to=date_to, limit=limit,
    )
    data["direct_rows"] = direct_rows if not keyword else search_query_rows
    data["search_query_rows"] = search_query_rows
    data["source_errors"].extend(report_errors)
    data["source_counts"] = {
        "serp_storage": data.get("serp_storage", "sqlite_local"),
        "serp": len(data["serp_rows"]),
        "serp_snapshots": len(data["snapshot_headers"]),
        "serp_snapshot_results": len(data["snapshot_results"]),
        "owned_site_positions": len(data["owned_site_rows"]),
        "assisted_owned_site_observations": sum(
            1 for row in data["snapshot_results"]
            if bool(row.get("is_owned"))
            and str(row.get("reliability") or "") == "unverified_assistant_observation"
        ),
        "serp_runs": len(data["run_journal"]),
        "direct": len(data["direct_rows"]),
        "audit": len(data["audit_rows"]),
        "competitors": len(data["competitor_rows"]),
        "chatgpt_assisted": sum(
            1 for row in data["competitor_rows"]
            if "chatgpt" in str(row.get("source") or "").lower()
            or "unverified_assistant" in str(row.get("rank_reliability") or "").lower()
        ),
        "search_queries": len(search_query_rows),
    }
    return data


def analyze_from_stores(
    db_path: str | Path,
    *,
    business_id: int | None = None,
    target_id: int | None = None,
    site_id: int | None = None,
    keyword: str | None = None,
    region: str | None = None,
    search_engine: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 2000,
) -> tuple[AnalysisResult, dict[str, Any]]:
    sources = collect_analytics_sources(
        db_path, business_id=business_id, target_id=target_id, site_id=site_id,
        keyword=keyword, region=region, search_engine=search_engine,
        date_from=date_from, date_to=date_to, limit=limit,
    )
    business = sources.get("business") or {}
    target = sources.get("target") or {}
    site = sources.get("site") or {}
    context = AnalysisContext(
        project_id=str(business.get("business_id") or ""),
        project_name=str(business.get("name") or ""),
        business_id=str(business.get("business_id") or ""),
        site_id=str(site.get("site_id") or ""),
        site_url=str(site.get("url") or ""),
        keyword=str(keyword or target.get("keyword") or ""),
        region=str(region or target.get("location_name") or ""),
        country_code=str(target.get("country_code") or ""),
        search_engine=str(search_engine or target.get("search_engine") or ""),
        language=str(target.get("language") or ""),
        period_from=str(date_from or ""),
        period_to=str(date_to or ""),
    )
    result = analyze_dataset(
        context=context,
        serp_rows=sources["serp_rows"],
        direct_rows=sources["direct_rows"],
        audit_rows=sources["audit_rows"],
        competitor_rows=sources["competitor_rows"],
    )
    result.data_quality["source_counts"] = dict(sources["source_counts"])
    result.data_quality["owned_site_positions"] = len(sources["owned_site_rows"])
    result.data_quality["full_serp_snapshot_results"] = len(sources["snapshot_results"])
    result.data_quality["serp_run_journal_entries"] = len(sources["run_journal"])
    result.data_quality["serp_storage"] = sources.get("serp_storage", "sqlite_local")
    result.data_quality["source_errors"] = list(sources["source_errors"])
    result.data_quality["direct_report_type"] = "search_query_detail" if keyword else "campaign_summary"
    result.data_quality["read_only"] = True
    return result, sources


def render_ai_dispatcher_analytics(st: Any, db_path: str | Path) -> None:
    """Render the AI Dispatcher panel inside the existing Zmeelov screen."""
    import datetime

    options = load_analytics_options(db_path)
    businesses, targets, sites = options["businesses"], options["targets"], options["sites"]
    st.divider()
    st.markdown("### 🧠 Анализ через AI Dispatcher")
    st.caption(
        "Сводит существующие данные Змеелова: SERP, конкурентов, аудит сайтов и "
        "сохранённые отчёты Директа. Источники открываются только на чтение; "
        "внешние AI API и платные маршруты не вызываются."
    )
    if not businesses and not targets and not sites:
        st.info("Реестр Змеелова пока не содержит данных для анализа.")
        return

    project_labels = {"Все проекты": None}
    project_labels.update({
        f"{item['name']} · {item['region'] or 'регион не указан'}": int(item["business_id"])
        for item in businesses if item.get("is_active", 1)
    })
    selected_project = st.selectbox("Проект / бизнес", list(project_labels), key="zmeelov_ai_project")
    business_id = project_labels[selected_project]
    project_targets = [item for item in targets if business_id is None or int(item["business_id"]) == business_id]
    project_sites = [item for item in sites if business_id is None or int(item["business_id"]) == business_id]

    regions = sorted({str(item["location_name"]) for item in project_targets if item.get("location_name")})
    selected_region = st.selectbox("Регион", ["Все регионы"] + regions, key="zmeelov_ai_region")
    region = None if selected_region == "Все регионы" else selected_region
    engines = sorted({str(item["search_engine"]) for item in project_targets if item.get("search_engine")})
    selected_engine = st.selectbox("Поисковая система", ["Все поисковики"] + engines, key="zmeelov_ai_engine")
    search_engine = None if selected_engine == "Все поисковики" else selected_engine

    target_options = {"Все запросы": None}
    for item in project_targets:
        if region and item.get("location_name") != region:
            continue
        if search_engine and item.get("search_engine") != search_engine:
            continue
        label = f"{item['keyword']} · {item['location_name']} · {item['search_engine']}"
        target_options[label] = item
    selected_target_label = st.selectbox("Поисковый запрос", list(target_options), key="zmeelov_ai_target")
    selected_target = target_options[selected_target_label]
    target_id = int(selected_target["target_id"]) if selected_target else None
    keyword = str(selected_target["keyword"]) if selected_target else None
    if selected_target:
        business_id = int(selected_target["business_id"])
        region = str(selected_target["location_name"])
        search_engine = str(selected_target["search_engine"])

    project_sites = [item for item in sites if business_id is None or int(item["business_id"]) == business_id]
    site_options = {"Все сайты": None}
    site_options.update({
        f"{item['url']} · {item['label'] or item['business_name']}": int(item["site_id"])
        for item in project_sites
    })
    selected_site_label = st.selectbox("Сайт для проверки аудита и SERP URL", list(site_options), key="zmeelov_ai_site")
    site_id = site_options[selected_site_label]
    if site_id is not None:
        selected_site = next((x for x in project_sites if int(x["site_id"]) == site_id), None)
        if selected_site:
            business_id = int(selected_site["business_id"])

    today = datetime.date.today()
    period = st.date_input(
        "Период анализа", value=(today - datetime.timedelta(days=30), today),
        max_value=today, key="zmeelov_ai_period",
    )
    if isinstance(period, (tuple, list)) and len(period) == 2:
        period_from, period_to = period
    else:
        period_from = period_to = period

    if st.button("Собрать анализ из хранилищ", key="zmeelov_ai_run", type="primary"):
        if period_from and period_to and period_from > period_to:
            st.warning("Начальная дата не может быть позже конечной.")
        else:
            with st.spinner("Читаю существующие данные и формирую выводы…"):
                result, sources = analyze_from_stores(
                    db_path, business_id=business_id, target_id=target_id,
                    site_id=site_id, keyword=keyword, region=region,
                    search_engine=search_engine,
                    date_from=period_from.isoformat() if period_from else None,
                    date_to=period_to.isoformat() if period_to else None,
                )
            st.session_state["zmeelov_ai_dispatcher_result"] = {
                "result": result, "source_counts": sources["source_counts"],
                "source_errors": sources["source_errors"],
            }

    saved = st.session_state.get("zmeelov_ai_dispatcher_result")
    if not saved:
        st.info("Выберите фильтры и нажмите «Собрать анализ из хранилищ».")
        return
    result = saved["result"]
    metrics = result.metrics
    st.markdown("#### Сводка")
    st.write(result.summary)
    for columns, items in [
        (st.columns(4), [
            ("Средняя позиция", metrics.get("average_position") if metrics.get("average_position") is not None else "—"),
            ("Показы", metrics.get("impressions") if metrics.get("impressions") is not None else "—"),
            ("Клики", metrics.get("clicks") if metrics.get("clicks") is not None else "—"),
            ("Расход", metrics.get("cost") if metrics.get("cost") is not None else "—"),
        ]),
        (st.columns(4), [
            ("Конверсии", metrics.get("conversions") if metrics.get("conversions") is not None else "—"),
            ("CTR", f"{metrics['ctr_percent']}%" if metrics.get("ctr_percent") is not None else "—"),
            ("CPC", metrics.get("average_cpc") if metrics.get("average_cpc") is not None else "—"),
            ("CPA", metrics.get("cost_per_conversion") if metrics.get("cost_per_conversion") is not None else "—"),
        ]),
    ]:
        for column, (label, value) in zip(columns, items):
            column.metric(label, value)

    st.markdown("#### Видимость собственных сайтов")
    own_columns = st.columns(2)
    own_columns[0].metric("Наблюдений собственных сайтов", metrics.get("owned_site_position_count", 0))
    own_average = metrics.get("owned_site_average_position")
    own_columns[1].metric("Средняя позиция собственных сайтов", own_average if own_average is not None else "—")

    st.markdown("#### Источники данных")
    counts = saved["source_counts"]
    st.dataframe(
        [{"Источник": label, "Строк": counts[key]} for key, label in [
            ("serp", "SERP-снимки"),
            ("direct", "Отчёты Яндекс.Директа"),
            ("search_queries", "Детализация поисковых фраз"),
            ("audit", "Страницы аудита сайтов"),
            ("competitors", "Наблюдения конкурентов"),
            ("chatgpt_assisted", "Снимки GPT (неподтверждённые)"),
            ("serp_snapshots", "Полные SERP-снимки"),
            ("serp_snapshot_results", "Результаты полных снимков"),
            ("owned_site_positions", "Позиции собственных сайтов"),
            ("assisted_owned_site_observations", "GPT-наблюдения по своим сайтам"),
            ("serp_runs", "Журнал запусков SERP"),
        ]],
        use_container_width=True, hide_index=True,
    )
    if result.findings:
        st.markdown("#### Выводы и рекомендации")
        st.dataframe(
            [{
                "Приоритет": item.get("severity", ""),
                "Вывод": item.get("title", ""),
                "Что обнаружено": item.get("detail", ""),
                "Следующий шаг": item.get("action", ""),
            } for item in result.findings],
            use_container_width=True, hide_index=True,
        )
    else:
        st.success("По загруженным данным явных аналитических сигналов не обнаружено.")
    with st.expander("Качество данных и ограничения"):
        st.json(result.data_quality)
        st.json(result.dispatcher)
    for error in saved["source_errors"]:
        st.warning(f"Источник временно недоступен: {error}")
