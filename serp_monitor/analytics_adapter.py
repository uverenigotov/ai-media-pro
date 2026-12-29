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


def _metric_number(value: Any) -> float:
    try:
        return max(0.0, float(str(value or "0").replace(" ", "").replace(",", ".")))
    except (TypeError, ValueError):
        return 0.0


def _build_search_query_insights(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate actual search terms and produce cautious, evidence-based actions."""
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        raw = row.get("raw_data") if isinstance(row.get("raw_data"), dict) else row
        query = str(raw.get("Query") or row.get("query_text") or "").strip()
        if not query:
            continue
        item = grouped.setdefault(query, {
            "query": query, "impressions": 0.0, "clicks": 0.0, "cost": 0.0,
            "generic_conversions": 0.0, "has_generic_conversions": False,
            "goal_conversions": {},
        })
        item["impressions"] += _metric_number(raw.get("Impressions", row.get("impressions")))
        item["clicks"] += _metric_number(raw.get("Clicks", row.get("clicks")))
        item["cost"] += _metric_number(raw.get("Cost", row.get("cost")))
        if "Conversions" in raw:
            item["has_generic_conversions"] = True
            item["generic_conversions"] += _metric_number(raw.get("Conversions"))
        for key, value in raw.items():
            key_text = str(key)
            if key_text.startswith("Conversions_") and key_text.endswith("_LC"):
                goal_id = key_text[len("Conversions_"):-len("_LC")]
                goals = item["goal_conversions"]
                goals[goal_id] = goals.get(goal_id, 0.0) + _metric_number(value)

    insights: list[dict[str, Any]] = []
    for item in grouped.values():
        goal_actions = sum(item["goal_conversions"].values())
        conversions = (
            item["generic_conversions"]
            if item["has_generic_conversions"] else goal_actions
        )
        if conversions > 0:
            status = "Есть конверсия"
            action = (
                "Сохранить запрос как результативный сигнал; проверить, какая посадочная "
                "страница лучше отвечает этому намерению, и усилить её органическую релевантность."
            )
        elif item["clicks"] > 0 and item["cost"] > 0:
            status = "Клики без конверсии"
            action = (
                "Проверить соответствие запроса странице, заметность телефона и формы. "
                "Не добавлять минус-фразу автоматически: сначала оценить качество запроса."
            )
        elif item["impressions"] > 0:
            status = "Показы без кликов"
            action = "Проверить соответствие объявления запросу и его привлекательность."
        else:
            status = "Недостаточно данных"
            action = "Накопить статистику; вывод пока не делать."
        insights.append({
            "query": item["query"],
            "impressions": int(item["impressions"]),
            "clicks": int(item["clicks"]),
            "cost": round(item["cost"], 2),
            "conversions": round(conversions, 2),
            "goal_actions": round(goal_actions, 2),
            "goal_conversions": dict(item["goal_conversions"]),
            "status": status,
            "recommended_action": action,
            "evidence": "Yandex Direct SEARCH_QUERY_PERFORMANCE_REPORT",
        })
    insights.sort(
        key=lambda item: (
            -item["conversions"], -item["clicks"], -item["cost"], item["query"].casefold()
        )
    )
    return insights


def _domain(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw if "://" in raw else f"https://{raw}")
        host = (parsed.hostname or "").rstrip(".")
        host = host.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        return ""
    return host[4:] if host.startswith("www.") else host


def _domain_matches(domain: str, registered_domain: str) -> bool:
    return bool(domain and registered_domain and (
        domain == registered_domain or domain.endswith("." + registered_domain)
    ))


def _owned_site_match(domain: str, owned_sites: list[dict[str, Any]], business_id: int) -> dict[str, Any] | None:
    for site in owned_sites:
        if int(site.get("business_id") or 0) != int(business_id):
            continue
        if _domain_matches(domain, str(site.get("domain") or _domain(site.get("url") or ""))):
            return site
    return None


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
        "owned_sites": [], "owned_page_rows": [], "competitor_page_rows": [],
        "query_suggestion_rows": [], "serp_event_rows": [], "collection_issue_rows": [],
        "event_classification_note": "",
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

        try:
            owned_sql = "SELECT site_id,business_id,url,label,is_active FROM serp_business_sites"
            owned_params: list[Any] = []
            if business_id is not None:
                owned_sql += " WHERE business_id=?"
                owned_params.append(int(business_id))
            for raw_site in conn.execute(owned_sql, owned_params).fetchall():
                site = dict(raw_site)
                site["domain"] = _domain(site.get("url") or "")
                sources["owned_sites"].append(site)
        except sqlite3.OperationalError:
            pass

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
                row["is_owned"] = metadata.get("is_owned")
                row["site_id"] = metadata.get("site_id")
                row["metadata"] = metadata
                result_domain = _domain(row.get("url") or "")
                matched_site = _owned_site_match(
                    result_domain, sources["owned_sites"], int(row.get("business_id") or 0)
                )
                if matched_site:
                    # The current project registry is authoritative when a historical
                    # snapshot predates the site's registration or used a stale flag.
                    row["is_owned"] = True
                    row["site_id"] = int(matched_site["site_id"])
                elif sources["owned_sites"] and row["is_owned"] is None:
                    # With a known project domain registry, non-matching results are
                    # competitors, not legacy company positions.
                    row["is_owned"] = False
                if site_id is not None:
                    selected_site = sources["site"] or {}
                    selected_domain = _domain(selected_site.get("url", ""))
                    if selected_domain and not _domain_matches(result_domain, selected_domain):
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
                f"""SELECT h.*, t.business_id FROM serp_snapshot_headers h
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
                row["page_health"] = report.get("page_health") if isinstance(report.get("page_health"), dict) else {}
                sources["audit_rows"].append(row)
                if row["page_health"].get("level") in {"critical", "weak", "attention"}:
                    sources["owned_page_rows"].append({
                        "business_id": row.get("business_id"), "business_name": row.get("business_name"),
                        "site_id": row.get("site_id"), "url": row.get("url"),
                        "page_health": row["page_health"], "status": row.get("status"),
                    })
                for inner in report.get("internal_pages") or []:
                    health = inner.get("page_health") if isinstance(inner.get("page_health"), dict) else {}
                    if health.get("level") in {"critical", "weak", "attention"}:
                        sources["owned_page_rows"].append({
                            "business_id": row.get("business_id"), "business_name": row.get("business_name"),
                            "site_id": row.get("site_id"), "url": inner.get("url"),
                            "page_health": health, "status": inner.get("status"),
                        })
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

        # Optional competitor-page audit history; absent before the first manual audit.
        try:
            page_where: list[str] = []
            page_params: list[Any] = []
            if business_id is not None:
                page_where.append("t.business_id=?"); page_params.append(int(business_id))
            if target_id is not None:
                page_where.append("p.target_id=?"); page_params.append(int(target_id))
            if keyword:
                page_where.append("t.keyword=?"); page_params.append(str(keyword))
            if region:
                page_where.append("t.location_name=?"); page_params.append(str(region))
            if search_engine:
                page_where.append("t.search_engine=?"); page_params.append(str(search_engine).lower())
            page_date_sql, page_date_params = _date_clause("p.checked_at", date_from, date_to)
            if page_date_sql:
                page_where.append(page_date_sql); page_params.extend(page_date_params)
            page_sql = "WHERE " + " AND ".join(page_where) if page_where else ""
            rows = conn.execute(
                f"""SELECT p.*, t.business_id, t.keyword, t.location_name AS region, t.search_engine
                    FROM serp_competitor_page_audit_pages p
                    JOIN serp_query_targets t ON t.target_id=p.target_id
                    {page_sql}
                    ORDER BY p.checked_at DESC, p.audit_id DESC LIMIT ?""",
                page_params + [max(1, min(int(limit), 5000))],
            ).fetchall()
            for raw in rows:
                row = dict(raw)
                row["report"] = _json_object(row.pop("report_json", "{}"))
                sources["competitor_page_rows"].append(row)
        except sqlite3.OperationalError:
            pass

        # Suggestions remain proposals; this adapter never activates them.
        try:
            suggestion_where = ["s.status='new'"]
            suggestion_params: list[Any] = []
            if business_id is not None:
                suggestion_where.append("s.business_id=?"); suggestion_params.append(int(business_id))
            if target_id is not None:
                suggestion_where.append("s.source_target_id=?"); suggestion_params.append(int(target_id))
            if keyword:
                suggestion_where.append("s.keyword=?"); suggestion_params.append(str(keyword))
            if region:
                suggestion_where.append("s.location_name=?"); suggestion_params.append(str(region))
            if search_engine:
                suggestion_where.append("s.search_engine=?"); suggestion_params.append(str(search_engine).lower())
            rows = conn.execute(
                f"""SELECT s.* FROM serp_query_suggestions s
                    WHERE {" AND ".join(suggestion_where)}
                    ORDER BY s.evidence_score DESC, s.last_seen_at DESC LIMIT ?""",
                suggestion_params + [max(1, min(int(limit), 500))],
            ).fetchall()
            for raw in rows:
                row = dict(raw)
                row["evidence"] = _json_object(row.pop("evidence_json", "{}"))
                sources["query_suggestion_rows"].append(row)
        except sqlite3.OperationalError:
            pass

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
    """Load campaign summaries and search-query details as separate datasets.

    Search-query rows are always loaded independently of the selected organic
    target keyword. Real search terms often differ from the tracked keyword;
    filtering them by literal substring hid useful demand and conversion data.
    For repeated report names and periods, only the newest immutable snapshot
    is used so refreshes do not double-count historical rows.
    """
    direct_rows: list[dict[str, Any]] = []
    search_query_rows: list[dict[str, Any]] = []
    errors: list[str] = []
    if business_id is not None and not campaign_ids:
        return direct_rows, search_query_rows, errors

    try:
        with _report_connection(db_path) as conn:
            if conn is None:
                return direct_rows, search_query_rows, errors

            base_where = ["s.date_from <= ?", "s.date_to >= ?"]
            base_params: list[Any] = [
                date_to or "9999-12-31",
                date_from or "0001-01-01",
            ]
            if campaign_ids:
                placeholders = ",".join("?" for _ in campaign_ids)
                base_where.append(f"r.campaign_id IN ({placeholders})")
                base_params.extend(campaign_ids)

            latest_snapshot = """
                s.snapshot_id = (
                    SELECT s2.snapshot_id
                    FROM serp_report_snapshots s2
                    WHERE s2.report_name = s.report_name
                      AND s2.date_from = s.date_from
                      AND s2.date_to = s.date_to
                    ORDER BY s2.created_at DESC, s2.snapshot_id DESC
                    LIMIT 1
                )
            """

            def read_report_rows(*, query_report: bool) -> list[dict[str, Any]]:
                where = [*base_where, latest_snapshot]
                params = list(base_params)
                if query_report:
                    where.append("s.report_name LIKE ?")
                    params.append("%SearchQueries%")
                else:
                    where.append("s.report_name NOT LIKE ?")
                    params.append("%SearchQueries%")

                rows = conn.execute(
                    f"""
                    SELECT s.snapshot_id, s.report_name, s.date_from, s.date_to,
                           s.created_at, r.report_date, r.campaign_id, r.campaign_name,
                           r.impressions, r.clicks, r.cost, r.ctr, r.avg_cpc, r.raw_json
                    FROM serp_report_snapshots s
                    JOIN serp_report_rows r ON r.snapshot_id = s.snapshot_id
                    WHERE {" AND ".join(where)}
                    ORDER BY s.created_at DESC, r.report_date DESC, r.clicks DESC
                    LIMIT ?
                    """,
                    params + [max(1, min(int(limit), 10000))],
                ).fetchall()

                output: list[dict[str, Any]] = []
                for raw in rows:
                    row = dict(raw)
                    raw_data = _json_object(row.pop("raw_json", "{}"))
                    row.update(raw_data)
                    row["raw_data"] = raw_data
                    if query_report:
                        query_text = str(raw_data.get("Query") or "").strip()
                        row["query_text"] = query_text
                        row["matches_target_keyword"] = bool(
                            keyword
                            and str(keyword).casefold() in query_text.casefold()
                        )
                    output.append(row)
                return output

            direct_rows = read_report_rows(query_report=False)
            search_query_rows = read_report_rows(query_report=True)
    except Exception as exc:
        errors.append(f"Отчёты Директа: {type(exc).__name__}")
    return direct_rows, search_query_rows, errors


def _load_external_analytics_snapshots(
    db_path: str | Path,
    *,
    business_id: int | None,
    site_id: int | None,
) -> dict[str, dict[str, Any]]:
    """Load the newest persisted Metrica and Webmaster snapshots for one project."""
    if business_id is None:
        return {}
    snapshots: dict[str, dict[str, Any]] = {}
    try:
        with _report_connection(db_path) as conn:
            if conn is None:
                return snapshots
            where = ["business_id = ?"]
            params: list[Any] = [int(business_id)]
            if site_id is not None:
                where.append("(site_id = ? OR site_id IS NULL)")
                params.append(int(site_id))
            rows = conn.execute(
                f"""
                SELECT source, business_id, site_id, date_from, date_to,
                       payload_json, created_at
                FROM serp_external_analytics_snapshots
                WHERE {" AND ".join(where)}
                ORDER BY created_at DESC
                """,
                params,
            ).fetchall()
            for raw in rows:
                row = dict(raw)
                source = str(row.get("source") or "")
                if source not in {"metrika", "webmaster"} or source in snapshots:
                    continue
                payload = _json_object(row.get("payload_json"))
                payload.update({
                    "business_id": int(row.get("business_id") or business_id),
                    "site_id": row.get("site_id"),
                    "date_from": row.get("date_from") or "",
                    "date_to": row.get("date_to") or "",
                    "snapshot_id": row.get("snapshot_id"),
                    "created_at": row.get("created_at"),
                })
                snapshots[source] = payload
    except Exception:
        # Older installations may not have the optional external snapshot table yet.
        return {}
    return snapshots


def _build_saved_serp_event_sources(sources: dict[str, Any], options: dict[str, Any]) -> None:
    """Build facts and collection issues from already-loaded snapshot rows; read-only."""
    from .serp_analytics import _classify_event_stream, _compare_pair

    headers = sources.get("snapshot_headers") or []
    results = sources.get("snapshot_results") or []
    target_rows = options.get("targets") or []
    businesses = options.get("businesses") or []
    business_by_slug = {str(row.get("slug") or ""): int(row["business_id"]) for row in businesses}
    targets_by_key = {
        (str(row.get("keyword") or ""), str(row.get("location_name") or ""),
         str(row.get("search_engine") or ""), int(row.get("business_id") or 0)): int(row["target_id"])
        for row in target_rows
    }
    result_groups: dict[str, list[dict[str, Any]]] = {}
    for raw in results:
        item = dict(raw)
        result_groups.setdefault(str(item.get("snapshot_id") or ""), []).append(item)

    snapshots_by_target: dict[int, list[dict[str, Any]]] = {}
    for raw in headers:
        header = dict(raw)
        metadata = header.get("metadata") if isinstance(header.get("metadata"), dict) else _json_object(header.get("metadata_json"))
        business_id = header.get("business_id")
        if business_id is None and header.get("business_slug"):
            business_id = business_by_slug.get(str(header.get("business_slug")))
        target_id = header.get("target_id")
        if target_id is None:
            target_id = targets_by_key.get((
                str(header.get("query_text") or ""), str(header.get("location_name") or ""),
                str(header.get("search_engine") or ""), int(business_id or 0),
            ))
        if target_id is None:
            continue
        reliability = str(header.get("reliability") or "")
        if not reliability and str(header.get("provider") or "") == "chatgpt_assisted":
            reliability = "unverified_assistant_observation"
        snapshot_id = str(header.get("snapshot_id") or "")
        snapshots_by_target.setdefault(int(target_id), []).append({
            "snapshot_id": snapshot_id, "target_id": int(target_id),
            "business_id": int(business_id or 0),
            "captured_at": str(header.get("captured_at") or ""),
            "provider": str(header.get("provider") or ""),
            "status": str(header.get("status") or ""),
            "reliability": reliability,
            "query_text": str(header.get("query_text") or ""),
            "organic_count": int(header.get("organic_count") or 0),
            "ad_count": int(header.get("ad_count") or 0),
            "metadata": metadata, "results": result_groups.get(snapshot_id, []),
        })

    runs_by_target: dict[int, list[dict[str, Any]]] = {}
    for raw in sources.get("run_journal") or []:
        run = dict(raw)
        run["metadata"] = run.get("metadata") if isinstance(run.get("metadata"), dict) else _json_object(run.get("metadata_json"))
        try:
            run_target_id = int(run.get("target_id"))
        except (TypeError, ValueError):
            run_business_id = run.get("business_id")
            if run_business_id is None and run.get("business_slug"):
                run_business_id = business_by_slug.get(str(run.get("business_slug")))
            run_target_id = targets_by_key.get((
                str(run.get("query_text") or ""), str(run.get("location_name") or ""),
                str(run.get("search_engine") or ""), int(run_business_id or 0),
            ))
        if run_target_id is None:
            continue
        runs_by_target.setdefault(int(run_target_id), []).append(run)
    for run_target_id in runs_by_target:
        snapshots_by_target.setdefault(run_target_id, [])

    all_facts: list[dict[str, Any]] = []
    all_issues: list[dict[str, Any]] = []
    notes: list[str] = []
    for target_id, snapshots in snapshots_by_target.items():
        target_info = next((row for row in target_rows if int(row.get("target_id") or 0) == target_id), {})
        business_id = int((snapshots[0].get("business_id") if snapshots else None) or target_info.get("business_id") or 0)
        owned_sites = [{
            "site_id": int(site["site_id"]), "url": site.get("url") or "",
            "domain": site.get("domain") or _domain(site.get("url") or ""),
        } for site in sources.get("owned_sites") or []
            if int(site.get("business_id") or 0) == business_id]
        measured = [
            row for row in snapshots
            if row.get("status") == "success" and row.get("reliability") == "provider_measured"
        ]
        measured.sort(key=lambda row: str(row.get("captured_at") or ""))
        comparisons = []
        skipped = []
        for index in range(1, len(measured)):
            older, newer = measured[index - 1], measured[index]
            if str(older.get("provider") or "") != str(newer.get("provider") or ""):
                skipped.append({"reason": "provider_changed"})
                continue
            comparisons.append(_compare_pair(older, newer, owned_sites))
        classification = _classify_event_stream(
            comparisons, runs_by_target.get(target_id, []), skipped, len(measured)
        )
        all_facts.extend(classification.get("factual_changes") or [])
        all_issues.extend(classification.get("collection_issues") or [])
        if classification.get("comparison_note"):
            notes.append(classification["comparison_note"])

    sources["serp_event_rows"] = all_facts
    sources["collection_issue_rows"] = all_issues
    sources["event_classification_note"] = "; ".join(dict.fromkeys(notes))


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
    data["external_snapshots"] = _load_external_analytics_snapshots(
        db_path, business_id=business_id, site_id=site_id
    )
    data["direct_rows"] = direct_rows if not keyword else search_query_rows
    data["search_query_rows"] = search_query_rows
    data["source_errors"].extend(report_errors)
    _build_saved_serp_event_sources(data, _read_registry_options(db_path))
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
        "metrika": len((data.get("external_snapshots", {}).get("metrika") or {}).get("report", {}).get("data") or []),
        "webmaster_queries": len((data.get("external_snapshots", {}).get("webmaster") or {}).get("queries", {}).get("text_indicator_to_statistics") or []),
        "weak_owned_pages": len(data["owned_page_rows"]),
        "competitor_page_audits": len(data["competitor_page_rows"]),
        "query_suggestions": len(data["query_suggestion_rows"]),
        "factual_serp_events": len(data["serp_event_rows"]),
        "collection_issues": len(data["collection_issue_rows"]),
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
        serp_event_rows=sources["serp_event_rows"],
        owned_page_rows=sources["owned_page_rows"],
        competitor_page_rows=sources["competitor_page_rows"],
        query_suggestion_rows=sources["query_suggestion_rows"],
        collection_issue_rows=sources["collection_issue_rows"],
    )
    from .external_search_sources import attach_external_source_insights
    external_counts = attach_external_source_insights(
        result, sources.get("external_snapshots") or {}, business_id
    )
    sources["source_counts"]["metrika"] = external_counts["metrika"]
    sources["source_counts"]["webmaster_queries"] = external_counts["webmaster_queries"]
    query_insights = _build_search_query_insights(sources.get("search_query_rows") or [])
    result.dispatcher["direct_search_query_insights"] = query_insights
    result.metrics["search_queries_analyzed"] = len(query_insights)
    result.metrics["search_queries_with_conversions"] = sum(
        1 for item in query_insights if item["conversions"] > 0
    )
    result.metrics["search_queries_clicks_without_conversions"] = sum(
        1 for item in query_insights
        if item["clicks"] > 0 and item["conversions"] <= 0
    )
    for item in query_insights:
        if item["clicks"] <= 0 and item["impressions"] <= 0:
            continue
        result.findings.append({
            "code": "direct_search_query_performance",
            "severity": "medium" if item["conversions"] <= 0 and item["clicks"] > 0 else "low",
            "title": f"Поисковый запрос: {item['query']}",
            "detail": (
                f"Показы: {item['impressions']}; клики: {item['clicks']}; "
                f"расход: {item['cost']:.2f}; конверсии/целевые действия: "
                f"{item['conversions']:.2f}."
            ),
            "action": item["recommended_action"],
        })
    result.data_quality["source_counts"] = dict(sources["source_counts"])
    result.data_quality["owned_site_positions"] = len(sources["owned_site_rows"])
    result.data_quality["full_serp_snapshot_results"] = len(sources["snapshot_results"])
    result.data_quality["serp_run_journal_entries"] = len(sources["run_journal"])
    result.data_quality["event_classification_note"] = sources.get("event_classification_note", "")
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

    project_labels = {
        f"{item['name']} · {item['region'] or 'регион не указан'}": int(item["business_id"])
        for item in businesses if item.get("is_active", 1)
    }
    # Keep projects isolated by default; the cross-project view is an explicit choice.
    project_labels["Все проекты"] = None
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
    selected_site = next(
        (x for x in project_sites if site_id is not None and int(x["site_id"]) == int(site_id)),
        None,
    )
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

    current_filter_key = (
        business_id, target_id, site_id, keyword, region, search_engine,
        period_from.isoformat() if period_from else None,
        period_to.isoformat() if period_to else None,
    )

    if business_id is not None:
        from .external_search_sources import render_external_search_sources
        render_external_search_sources(
            st,
            db_path=str(db_path),
            businesses=businesses,
            business_id=business_id,
            site_id=site_id,
            project_sites=project_sites,
            selected_site=selected_site,
            date_from=period_from,
            date_to=period_to,
        )
    else:
        st.info("Выберите отдельный проект, чтобы подключить Метрику и Вебмастер без смешивания данных.")

    # Direct reports are refreshed only after an explicit click. The request is
    # scoped to campaigns assigned to the selected business; never fall back to
    # all campaigns when a project has no mapping.
    st.markdown("#### Обновление поисковой аналитики Яндекс.Директа")
    st.caption(
        "Загружает фактические поисковые запросы, показы, клики, расход и "
        "конверсии по целям Метрики. Это чтение отчётов: настройки кампании "
        "и рекламный бюджет не изменяются."
    )
    pending_bundle = st.session_state.get("zmeelov_ai_query_pending")
    if pending_bundle:
        pending_for_current = (
            business_id is not None
            and int(pending_bundle.get("business_id") or 0) == int(business_id)
        )
        if pending_for_current:
            if st.button(
                "Проверить готовность отчёта поисковых запросов",
                key="zmeelov_ai_query_retry",
            ):
                try:
                    from .direct_api import YandexDirectConfig
                    from .direct_analytics import retry_search_query_report
                    try:
                        direct_config = YandexDirectConfig.from_env(st.secrets)
                    except Exception:
                        direct_config = YandexDirectConfig.from_env()
                    if direct_config is None:
                        st.warning("OAuth-токен Яндекс.Директа не найден в защищённых настройках.")
                    else:
                        with st.spinner("Проверяю готовность отчёта Яндекс.Директа…"):
                            refreshed = retry_search_query_report(
                                str(db_path), direct_config, pending_bundle["params"]
                            )
                        if refreshed["status"] == "saved":
                            st.session_state["zmeelov_ai_query_pending"] = None
                            st.session_state["zmeelov_ai_query_last_refresh"] = refreshed
                            st.success(
                                f"Отчёт сохранён: {refreshed['rows_count']} строк. "
                                "Теперь запустите анализ из хранилищ."
                            )
                        else:
                            retry_note = (
                                f" Повторите через {refreshed['retry_in']} сек."
                                if refreshed.get("retry_in") else ""
                            )
                            st.info("Отчёт ещё формируется." + retry_note)
                except Exception as exc:
                    st.error(f"Не удалось получить отчёт: {type(exc).__name__}.")
        else:
            st.warning(
                "Есть отчёт в очереди для другого проекта. Вернитесь к тому проекту, "
                "чтобы проверить его с исходными параметрами."
            )
    else:
        if st.button(
            "Загрузить свежие поисковые запросы и конверсии",
            key="zmeelov_ai_query_refresh",
        ):
            if business_id is None:
                st.warning("Выберите отдельный проект, а не «Все проекты».")
            elif not period_from or not period_to or period_from > period_to:
                st.warning("Проверьте даты периода.")
            else:
                campaign_ids = [
                    str(item["campaign_id"])
                    for item in options["assignments"]
                    if int(item.get("business_id") or 0) == int(business_id)
                ]
                if not campaign_ids:
                    st.warning(
                        "Для выбранного проекта нет привязанных кампаний. "
                        "Сначала сопоставьте кампанию в реестре Змеелова."
                    )
                else:
                    try:
                        from .direct_api import YandexDirectConfig
                        from .direct_analytics import refresh_search_query_report
                        try:
                            direct_config = YandexDirectConfig.from_env(st.secrets)
                        except Exception:
                            direct_config = YandexDirectConfig.from_env()
                        if direct_config is None:
                            st.warning(
                                "OAuth-токен Яндекс.Директа не найден в Secrets. "
                                "Добавьте YANDEX_DIRECT_TOKEN."
                            )
                        else:
                            goal_ids = st.session_state.get(
                                "zmeelov_goal_ids_text",
                                st.session_state.get("zmeelov_goal_ids_input", ""),
                            )
                            report_name = (
                                f"AI_MEDIA_PRO_Zmeelov_SearchQueries_"
                                f"{period_from.isoformat()}_{period_to.isoformat()}_"
                                f"{'_'.join(campaign_ids)}"
                            )
                            with st.spinner(
                                "Запрашиваю поисковые фразы и конверсии из Яндекс.Директа…"
                            ):
                                refreshed = refresh_search_query_report(
                                    str(db_path),
                                    direct_config,
                                    campaign_ids=campaign_ids,
                                    date_from=period_from.isoformat(),
                                    date_to=period_to.isoformat(),
                                    goal_ids=goal_ids,
                                    report_name=report_name,
                                )
                            if refreshed["status"] == "saved":
                                st.session_state["zmeelov_ai_query_last_refresh"] = refreshed
                                st.success(
                                    f"Отчёт сохранён: {refreshed['rows_count']} строк. "
                                    "Теперь запустите анализ из хранилищ."
                                )
                            else:
                                st.session_state["zmeelov_ai_query_pending"] = {
                                    "business_id": int(business_id),
                                    "params": refreshed["pending_params"],
                                }
                                retry_note = (
                                    f" Повторите через {refreshed['retry_in']} сек."
                                    if refreshed.get("retry_in") else ""
                                )
                                st.info("Яндекс поставил отчёт в очередь." + retry_note)
                    except ValueError as exc:
                        st.warning(str(exc))
                    except Exception as exc:
                        st.error(f"Не удалось обновить отчёт: {type(exc).__name__}.")

    last_refresh = st.session_state.get("zmeelov_ai_query_last_refresh")
    if last_refresh:
        st.caption(
            f"Последнее обновление: сохранено строк {last_refresh.get('rows_count', 0)}; "
            f"кампании: {', '.join(last_refresh.get('campaign_ids') or []) or '—'}."
        )
    goal_text = st.session_state.get("zmeelov_goal_ids_text") or ""
    if goal_text.strip():
        st.caption("Цели Метрики для детализации: " + goal_text.strip())
    else:
        st.caption(
            "ID целей не заданы: отчёт запросит общие конверсии. "
            "Для разбивки по каждой цели заполните поле ID целей в блоке Reports API выше."
        )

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
            from .external_search_sources import attach_external_source_insights
            external_counts = attach_external_source_insights(
                result, st.session_state, business_id
            )
            sources["source_counts"]["metrika"] = external_counts["metrika"]
            sources["source_counts"]["webmaster_queries"] = external_counts["webmaster_queries"]
            task_summary = {"created": 0, "refreshed": 0, "total_candidates": 0}
            outcome_summary = {"checked": 0, "updated": 0}
            if business_id is not None and site_id is not None:
                from .seo_task_manager import refresh_seo_task_outcomes
                outcome_summary = refresh_seo_task_outcomes(
                    db_path,
                    business_id=int(business_id),
                    site_id=int(site_id),
                    target_id=target_id,
                    position_history=sources.get("serp_rows") or [],
                )
                from .seo_task_manager import prepare_seo_tasks
                selected_business = next(
                    (item for item in businesses if int(item["business_id"]) == int(business_id)),
                    None,
                )
                selected_site = next(
                    (item for item in project_sites if int(item["site_id"]) == int(site_id)),
                    None,
                )
                selected_target_row = next(
                    (item for item in targets if target_id is not None and int(item["target_id"]) == int(target_id)),
                    None,
                )
                if selected_business and selected_site:
                    task_summary = prepare_seo_tasks(
                        db_path,
                        business=selected_business,
                        site=selected_site,
                        target=selected_target_row,
                        brief={
                            "page_url": selected_site["url"],
                            "keyword": keyword or "",
                            "position_history": sources.get("serp_rows") or [],
                            "expected_effect": (
                                "Действия сформированы по сохранённым данным Змеелова. "
                                "Любое изменение сайта требует отдельного подтверждения; "
                                "эффект проверяется последующими измеренными SERP-снимками."
                            ),
                        },
                        action_plan=result.action_plan,
                    )
            st.session_state["zmeelov_ai_dispatcher_result"] = {
                "result": result, "source_counts": sources["source_counts"],
                "source_errors": sources["source_errors"],
                "search_query_rows": sources.get("search_query_rows") or [],
                "task_summary": task_summary,
                "outcome_summary": outcome_summary,
                "filter_key": current_filter_key,
            }

    saved = st.session_state.get("zmeelov_ai_dispatcher_result")
    if not saved:
        st.info("Выберите проект и фильтры, затем нажмите «Собрать анализ из хранилищ».")
        return
    if saved.get("filter_key") != current_filter_key:
        st.info("Фильтры изменились. Запустите анализ заново, чтобы не смешивать данные разных проектов.")
        return
    result = saved["result"]
    metrics = result.metrics
    task_summary = saved.get("task_summary") or {}
    if task_summary.get("total_candidates"):
        st.caption(
            f"Автоматически подготовлено SEO-задач: {task_summary.get('created', 0)} новых, "
            f"{task_summary.get('refreshed', 0)} актуализировано. "
            "Задачи сохранены локально; сайт не изменялся."
        )
    outcome_summary = saved.get("outcome_summary") or {}
    if outcome_summary.get("updated"):
        st.caption(
            f"Обновлён контроль результата для {outcome_summary['updated']} выполненных SEO-задач "
            "по новым измеренным SERP-данным."
        )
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

    metrika_insight = result.dispatcher.get("metrika_read_only")
    if metrika_insight:
        st.markdown("#### Яндекс Метрика — подтверждение трафика и целей")
        st.caption(
            f"Счётчик {metrika_insight.get('counter_id')} · "
            f"{metrika_insight.get('date_from')} — {metrika_insight.get('date_to')}"
        )
        goal_totals = metrika_insight.get("goal_totals") or {}
        if goal_totals:
            st.dataframe(
                [{"Цель": name, "Достижения": value} for name, value in goal_totals.items()],
                use_container_width=True, hide_index=True,
            )
        traffic_rows = metrika_insight.get("traffic_source_rows") or []
        if traffic_rows:
            st.dataframe(traffic_rows, use_container_width=True, hide_index=True)

    webmaster_insight = result.dispatcher.get("webmaster_read_only")
    if webmaster_insight:
        st.markdown("#### Яндекс Вебмастер — органическая видимость")
        summary = webmaster_insight.get("summary") or {}
        webmaster_columns = st.columns(3)
        webmaster_columns[0].metric("Страниц в поиске", summary.get("searchable_pages_count", "—"))
        webmaster_columns[1].metric("Исключено страниц", summary.get("excluded_pages_count", "—"))
        webmaster_columns[2].metric("ИКС", summary.get("sqi", "—"))
        organic_rows = webmaster_insight.get("organic_queries") or []
        if organic_rows:
            st.dataframe(organic_rows, use_container_width=True, hide_index=True)

    st.markdown("#### Видимость собственных сайтов")
    own_columns = st.columns(2)
    own_columns[0].metric("Наблюдений собственных сайтов", metrics.get("owned_site_position_count", 0))
    own_average = metrics.get("owned_site_average_position")
    own_columns[1].metric("Средняя позиция собственных сайтов", own_average if own_average is not None else "—")

    visibility_strategy = result.dispatcher.get("owned_visibility_strategy")
    if visibility_strategy:
        st.markdown("#### Стратегическая цель: два собственных сайта в ТОП-10")
        st.caption(visibility_strategy["goal"])
        strategy_metrics = visibility_strategy["metrics"]
        strategy_columns = st.columns(3)
        strategy_columns[0].metric("Запросов проверено", strategy_metrics["queries_analyzed"])
        strategy_columns[1].metric("Два сайта в ТОП-10", strategy_metrics["queries_with_two_owned_sites_top10"])
        strategy_columns[2].metric("Позиции 2 и 3", strategy_metrics["queries_with_preferred_positions_2_3"])
        if visibility_strategy["opportunities"]:
            st.dataframe([{
                "Запрос": item["keyword"],
                "Регион": item["region"],
                "Поиск": item["search_engine"].upper(),
                "Собственных сайтов в ТОП-10": item["owned_top10_count"],
                "Позиции": ", ".join(str(value) for value in item["owned_positions"]) or "—",
                "Статус": item["status"],
                "Приоритет": item["priority"],
                "Следующий шаг": item["recommended_action"],
            } for item in visibility_strategy["opportunities"]], use_container_width=True, hide_index=True)
        for limitation in visibility_strategy["limitations"]:
            st.caption("Ограничение: " + limitation)

    query_rows = saved.get("search_query_rows") or []
    if query_rows:
        st.markdown("#### Фактические поисковые запросы и конверсии")
        st.caption(
            "Это реальные запросы пользователей из отчёта Директа, а не список "
            "добавленных ключевых фраз. Конверсии с суффиксом _LC относятся к "
            "отдельным целям Метрики; сумма целей означает целевые действия, "
            "а не обязательно уникальных клиентов."
        )
        query_view = []
        for row in query_rows:
            raw_data = row.get("raw_data") if isinstance(row.get("raw_data"), dict) else row
            query_view.append({
                "Поисковый запрос": raw_data.get("Query") or row.get("query_text") or "—",
                "Кампания": raw_data.get("CampaignName") or row.get("campaign_name") or "—",
                "Группа": raw_data.get("AdGroupName") or "—",
                "Показы": raw_data.get("Impressions", row.get("impressions")),
                "Клики": raw_data.get("Clicks", row.get("clicks")),
                "Расход": raw_data.get("Cost", row.get("cost")),
                "CTR": raw_data.get("Ctr", row.get("ctr")),
                "CPC": raw_data.get("AvgCpc", row.get("avg_cpc")),
                "Конверсии": raw_data.get("Conversions", "—"),
                "Цели Метрики": "; ".join(
                    f"{key.removeprefix('Conversions_').removesuffix('_LC')}: {value}"
                    for key, value in raw_data.items()
                    if str(key).startswith("Conversions_") and str(key).endswith("_LC")
                ) or "—",
            })
        st.dataframe(query_view, use_container_width=True, hide_index=True)
        no_conversion_rows = [
            row for row in query_rows
            if _metric_number((row.get("raw_data") or row).get("Clicks")) > 0
            and not any(
                _metric_number(value) > 0
                for key, value in (row.get("raw_data") or row).items()
                if key == "Conversions" or (
                    str(key).startswith("Conversions_") and str(key).endswith("_LC")
                )
            )
        ]
        insights = result.dispatcher.get("direct_search_query_insights") or []
        if insights:
            st.markdown("#### Целеуказания по поисковым запросам")
            st.dataframe([{
                "Запрос": item["query"],
                "Показы": item["impressions"],
                "Клики": item["clicks"],
                "Расход": item["cost"],
                "Конверсии / целевые действия": item["conversions"],
                "Статус": item["status"],
                "Следующий шаг": item["recommended_action"],
            } for item in insights], use_container_width=True, hide_index=True)
        if no_conversion_rows:
            st.warning(
                f"Найдено поисковых запросов с кликами без зафиксированных конверсий: "
                f"{len(no_conversion_rows)}. Это повод проверить соответствие страницы "
                "и качество трафика; автоматически добавлять минус-фразы Змеелов не будет."
            )
    else:
        st.info(
            "Детализация поисковых запросов пока не сохранена за выбранный период. "
            "Нажмите «Загрузить свежие поисковые запросы и конверсии» выше."
        )

    st.markdown("#### Источники данных")
    counts = saved["source_counts"]
    st.dataframe(
        [{"Источник": label, "Строк": counts[key]} for key, label in [
            ("serp", "SERP-снимки"),
            ("direct", "Отчёты Яндекс.Директа"),
            ("search_queries", "Детализация поисковых фраз"),
            ("metrika", "Строки Яндекс Метрики"),
            ("webmaster_queries", "Органические запросы Вебмастера"),
            ("audit", "Страницы аудита сайтов"),
            ("competitors", "Наблюдения конкурентов"),
            ("chatgpt_assisted", "Снимки GPT (неподтверждённые)"),
            ("serp_snapshots", "Полные SERP-снимки"),
            ("serp_snapshot_results", "Результаты полных снимков"),
            ("owned_site_positions", "Позиции собственных сайтов"),
            ("assisted_owned_site_observations", "GPT-наблюдения по своим сайтам"),
            ("serp_runs", "Журнал запусков SERP"),
            ("weak_owned_pages", "Слабые страницы своих сайтов"),
            ("competitor_page_audits", "Аудиты страниц конкурентов"),
            ("query_suggestions", "Новые фразы-кандидаты"),
            ("factual_serp_events", "Фактические изменения SERP"),
            ("collection_issues", "Проблемы получения данных"),
        ]],
        use_container_width=True, hide_index=True,
    )
    if result.explanations:
        st.markdown("#### Возможные причины изменений (гипотезы)")
        st.dataframe([{
            "Сайт": row.get("subject"), "Событие": row.get("event_type"),
            "Возможные факторы": row.get("possible_factors"),
            "Уверенность": row.get("confidence"), "Ограничение": row.get("note"),
        } for row in result.explanations], use_container_width=True, hide_index=True)
    if result.action_plan:
        st.markdown("#### Приоритетный план SEO-работ")
        st.dataframe([{
            "Приоритет": row.get("priority"), "Задача": row.get("task"),
            "Основание": row.get("reason"), "Доказательства": row.get("evidence"),
            "Подтверждение": "Требуется",
        } for row in result.action_plan], use_container_width=True, hide_index=True)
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
