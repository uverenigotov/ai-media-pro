"""Scheduled Google/Yandex SERP collection with a conservative XMLstock budget."""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .competitor_monitor import scan_competitor_target
from .neon_history import _target_key, ensure_neon_serp_schema
from .scheduler_registry import build_scheduler_registry, load_scheduler_registry, restore_scheduler_registry


MOSCOW = ZoneInfo("Europe/Moscow")
# Deprecated compatibility constants; runtime limits are calculated from budget and active targets.
DEFAULT_MAX_REQUESTS_PER_CYCLE = 0
DEFAULT_MAX_REQUESTS_PER_DAY = 0
DEFAULT_XMLSTOCK_COST_PER_1000_RUB = 25.0
DEFAULT_XMLSTOCK_GOOGLE_COST_PER_1000_RUB = 25.0
# Shared conservative ceiling for combined Google XML + Yandex Live XMLstock usage.
DEFAULT_XMLSTOCK_DAILY_BUDGET_RUB = 0.55
DEFAULT_SERPER_TOTAL_REQUEST_LIMIT = 0
DEFAULT_SERPAPI_MONTHLY_REQUEST_LIMIT = 250


def _positive_int(value: Any, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, parsed)


def _nonnegative_int(value: Any, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, parsed)


def _nonnegative_float(value: Any, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, parsed)


def _positive_float(value: Any, default: float) -> float:
    parsed = _nonnegative_float(value, default)
    return parsed if parsed > 0 else default


def xmlstock_stop_reason(exc: Exception) -> str | None:
    if getattr(exc, "error_type", "") != "XMLstockAPIError":
        return None
    match = re.search(r"\(код\s+(\d+)\)", str(exc), flags=re.IGNORECASE)
    if not match:
        return None
    return {
        "200": "insufficient_balance",
        "32": "provider_daily_limit",
        "31": "invalid_user_id",
        "42": "invalid_api_key",
        "55": "provider_rate_limit",
        "101": "provider_unavailable",
        "110": "no_free_channels",
    }.get(match.group(1))


def scheduler_settings(env: Any = None) -> dict[str, Any]:
    source = env if env is not None else os.environ
    getter = source.get
    requested_budget = _nonnegative_float(
        getter("ZMELOV_XMLSTOCK_DAILY_BUDGET_RUB"),
        DEFAULT_XMLSTOCK_DAILY_BUDGET_RUB,
    )
    allow_budget_increase = str(
        getter("ZMELOV_ALLOW_HIGHER_XMLSTOCK_BUDGET") or ""
    ).strip().lower() in {"1", "true", "yes"}
    approved_budget = (
        requested_budget
        if allow_budget_increase
        else min(requested_budget, DEFAULT_XMLSTOCK_DAILY_BUDGET_RUB)
    )
    return {
        "checks_per_day": _positive_int(getter("ZMELOV_CHECKS_PER_DAY"), 2),
        "xmlstock_cost_per_1000_rub": max(
            DEFAULT_XMLSTOCK_COST_PER_1000_RUB,
            _positive_float(
                getter("XMLSTOCK_YANDEX_LIVE_COST_PER_1000_RUB"),
                DEFAULT_XMLSTOCK_COST_PER_1000_RUB,
            ),
        ),
        "xmlstock_google_cost_per_1000_rub": max(
            DEFAULT_XMLSTOCK_GOOGLE_COST_PER_1000_RUB,
            _positive_float(
                getter("XMLSTOCK_GOOGLE_COST_PER_1000_RUB"),
                DEFAULT_XMLSTOCK_GOOGLE_COST_PER_1000_RUB,
            ),
        ),
        "xmlstock_daily_budget_rub": approved_budget,
        "competitor_alert_min_shift": _positive_int(
            getter("ZMELOV_COMPETITOR_ALERT_MIN_SHIFT"), 3
        ),
        "serper_total_request_limit": _nonnegative_int(
            getter("ZMELOV_SERPER_TOTAL_REQUEST_LIMIT"),
            DEFAULT_SERPER_TOTAL_REQUEST_LIMIT,
        ),
        "serpapi_monthly_request_limit": min(
            _positive_int(getter("ZMELOV_SERPAPI_MONTHLY_REQUEST_LIMIT"), DEFAULT_SERPAPI_MONTHLY_REQUEST_LIMIT),
            DEFAULT_SERPAPI_MONTHLY_REQUEST_LIMIT,
        ),
    }


def effective_cycle_request_limit(configured_limit: int, env: Any) -> int:
    """Apply provider-specific free-tier limits to a dynamically calculated cycle budget."""
    from .serp_providers import get_google_provider_name

    limit = max(0, int(configured_limit))
    if limit <= 0:
        return 0
    provider = get_google_provider_name(env)
    if provider == "serpapi" and str(env.get("SERPAPI_API_KEY") or "").strip():
        # Keep the existing free-tier pacing: at most eight total target requests per cycle.
        return min(limit, 8)
    return limit


def budget_limited_cycle_request_limit(
    targets: list[dict[str, Any]], settings: dict[str, Any], env: Any
) -> int:
    """Calculate the cycle cap from active goals, provider price, frequency and approved spend."""
    from .serp_providers import get_google_provider_name, get_yandex_provider_name

    if not targets:
        return 0
    checks_per_day = max(1, int(settings.get("checks_per_day") or 2))
    daily_budget = max(0.0, float(settings.get("xmlstock_daily_budget_rub") or 0.0))
    yandex_provider = get_yandex_provider_name(env)
    google_provider = get_google_provider_name(env)
    allow_yandex_search_api = str(
        env.get("ZMELOV_ALLOW_YANDEX_SEARCH_API") or ""
    ).strip().lower() in {"1", "true", "yes"}
    if yandex_provider == "yandex_search_api" and not allow_yandex_search_api:
        yandex_provider = "xmlstock"
    request_costs = []
    for target in targets:
        engine = str(target.get("search_engine") or "").lower()
        provider = google_provider if engine == "google" else yandex_provider
        if provider == "xmlstock":
            price = (
                float(settings.get("xmlstock_google_cost_per_1000_rub") or 0.0)
                if engine == "google"
                else float(settings.get("xmlstock_cost_per_1000_rub") or 0.0)
            )
            request_costs.append(max(0.0, price) / 1000.0)
        else:
            request_costs.append(0.0)
    average_unit_cost = (
        sum(request_costs) / len(request_costs) if request_costs else 0.0
    )
    if average_unit_cost <= 0:
        calculated_limit = len(targets)
    else:
        cycle_budget = daily_budget / checks_per_day
        # This is a fair planning estimate across the configured target mix.
        # The per-request daily reservation below remains the hard spend guard,
        # so a more expensive-than-average selected target can never overspend.
        calculated_limit = min(
            len(targets),
            int((cycle_budget + 1e-9) / average_unit_cost),
        )
    return effective_cycle_request_limit(calculated_limit, env)


def estimate_xmlstock_cost(request_count: int, cost_per_1000_rub: float) -> float:
    return round(max(0, int(request_count)) * max(0.0, float(cost_per_1000_rub)) / 1000.0, 6)


def select_due_targets(
    targets: list[dict[str, Any]],
    last_checked: dict[str, str],
    limit: int,
) -> list[dict[str, Any]]:
    """Prioritize targets with no history, then the oldest checked target."""
    ordered = sorted(
        targets,
        key=lambda target: (
            last_checked.get(_target_key(target), ""),
            str(target.get("business_slug") or ""),
            str(target.get("keyword") or ""),
            str(target.get("search_engine") or ""),
        ),
    )
    return ordered[:max(0, int(limit))]


def _target_pair_key(target: dict[str, Any]) -> tuple[str, ...]:
    return (
        str(target.get("business_id") or target.get("business_slug") or ""),
        str(target.get("keyword") or "").strip().casefold(),
        str(target.get("location_name") or "").strip().casefold(),
        str(target.get("country_code") or "").strip().upper(),
        str(target.get("language") or "ru").strip().lower(),
    )


def select_due_target_groups(
    targets: list[dict[str, Any]],
    last_checked: dict[str, str],
    limit: int,
) -> list[dict[str, Any]]:
    """Select complete Google/Yandex pairs so one engine is not split into another cycle."""
    groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for target in targets:
        groups.setdefault(_target_pair_key(target), []).append(target)

    ordered_groups = sorted(
        groups.values(),
        key=lambda group: (
            min((last_checked.get(_target_key(item), "") for item in group), default=""),
            _target_pair_key(group[0]),
        ),
    )
    # Round-robin across business projects so a larger or older registry cannot
    # consume every cycle before the second project is checked.
    by_business: dict[str, list[list[dict[str, Any]]]] = {}
    for group in ordered_groups:
        business_key = str(group[0].get("business_slug") or group[0].get("business_id") or "")
        by_business.setdefault(business_key, []).append(group)
    business_keys = sorted(by_business)
    selected: list[dict[str, Any]] = []
    cap = max(0, int(limit))
    round_index = 0
    while len(selected) < cap and any(round_index < len(by_business[key]) for key in business_keys):
        for business_key in business_keys:
            groups_for_business = by_business[business_key]
            if round_index >= len(groups_for_business):
                continue
            group = groups_for_business[round_index]
            if len(selected) + len(group) <= cap:
                selected.extend(sorted(group, key=lambda item: str(item.get("search_engine") or "")))
        round_index += 1
    return selected


def select_active_assigned_targets(
    registry: dict[str, Any], db_path: str | Path
) -> list[dict[str, Any]]:
    """Select targets from a LOCAL registry snapshot after remote IDs are remapped."""
    from .query_registry import list_query_targets

    active_businesses = {
        int(row["business_id"])
        for row in registry.get("businesses", [])
        if int(row.get("is_active", 0)) == 1
    }
    active_site_ids = {
        int(row["site_id"])
        for row in registry.get("sites", [])
        if int(row.get("is_active", 0)) == 1
        and int(row["business_id"]) in active_businesses
    }
    assigned_target_ids = {
        int(row["target_id"])
        for row in registry.get("assignments", [])
        if int(row["site_id"]) in active_site_ids
    }
    return [
        row for row in list_query_targets(db_path, include_inactive=False)
        if int(row["business_id"]) in active_businesses
        and int(row["target_id"]) in assigned_target_ids
    ]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slot_key(now: datetime) -> tuple[str, str]:
    local = now.astimezone(MOSCOW)
    minute_of_day = local.hour * 60 + local.minute
    if abs(minute_of_day - 9 * 60) <= 120:
        slot = "09"
    elif abs(minute_of_day - 21 * 60) <= 120:
        slot = "21"
    else:
        slot = "manual-" + local.strftime("%H%M")
    return local.date().isoformat(), f"{local.date().isoformat()}-{slot}"


def _ensure_scheduler_tables(db_path: str | Path) -> None:
    from publishing.store import connect

    with connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS zmeelov_serp_scheduler_runs (
                run_id TEXT PRIMARY KEY,
                run_date TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                requests_total INTEGER NOT NULL DEFAULT 0,
                xmlstock_requests INTEGER NOT NULL DEFAULT 0,
                estimated_cost_rub REAL NOT NULL DEFAULT 0,
                report_json TEXT NOT NULL DEFAULT '{}'
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS zmeelov_serp_scheduler_usage (
                usage_date TEXT PRIMARY KEY,
                requests_total INTEGER NOT NULL DEFAULT 0,
                xmlstock_requests INTEGER NOT NULL DEFAULT 0,
                estimated_cost_rub REAL NOT NULL DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS zmeelov_serp_scheduler_reports (
                report_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                report_type TEXT NOT NULL,
                created_at TEXT NOT NULL,
                report_json TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS zmeelov_serp_scheduler_google_usage (
                provider TEXT NOT NULL,
                usage_period TEXT NOT NULL,
                requests_total INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(provider, usage_period)
            )
        """)


def _claim_run(db_path: str | Path, run_id: str, run_date: str) -> bool:
    from publishing.store import connect

    with connect(db_path) as conn:
        cursor = conn.execute("""
            INSERT INTO zmeelov_serp_scheduler_runs
                (run_id, run_date, status, started_at)
            VALUES (?, ?, 'running', ?)
            ON CONFLICT(run_id) DO NOTHING
        """, (run_id, run_date, _now_iso()))
        return int(cursor.rowcount or 0) == 1


def _reserve_request(
    db_path: str | Path,
    *,
    usage_date: str,
    is_xmlstock: bool,
    cost_per_request: float,
    xmlstock_daily_budget_rub: float,
    google_provider: str | None = None,
    google_usage_period: str | None = None,
    google_request_limit: int = 0,
    google_daily_request_limit: int = 0,
) -> tuple[bool, str]:
    """Reserve usage before an outbound request; failures still count conservatively."""
    from publishing.store import connect

    with connect(db_path) as conn:
        conn.execute("""
            INSERT INTO zmeelov_serp_scheduler_usage
                (usage_date, requests_total, xmlstock_requests, estimated_cost_rub)
            VALUES (?, 0, 0, 0)
            ON CONFLICT(usage_date) DO NOTHING
        """, (usage_date,))
        row = conn.execute("""
            SELECT requests_total, xmlstock_requests, estimated_cost_rub
            FROM zmeelov_serp_scheduler_usage WHERE usage_date=? FOR UPDATE
        """, (usage_date,)).fetchone()
        requests_total = int(row["requests_total"] or 0)
        spent = float(row["estimated_cost_rub"] or 0)
        if google_provider == "serpapi" and google_daily_request_limit > 0:
            daily_provider = f"{google_provider}_daily"
            conn.execute("""
                INSERT INTO zmeelov_serp_scheduler_google_usage
                    (provider, usage_period, requests_total)
                VALUES (?, ?, 0)
                ON CONFLICT(provider, usage_period) DO NOTHING
            """, (daily_provider, usage_date))
            daily_google_row = conn.execute("""
                SELECT requests_total FROM zmeelov_serp_scheduler_google_usage
                WHERE provider=? AND usage_period=? FOR UPDATE
            """, (daily_provider, usage_date)).fetchone()
            if int(daily_google_row["requests_total"] or 0) >= google_daily_request_limit:
                return False, "google_provider_daily_limit"
        if google_provider and google_usage_period and google_request_limit > 0:
            conn.execute("""
                INSERT INTO zmeelov_serp_scheduler_google_usage
                    (provider, usage_period, requests_total)
                VALUES (?, ?, 0)
                ON CONFLICT(provider, usage_period) DO NOTHING
            """, (google_provider, google_usage_period))
            google_row = conn.execute("""
                SELECT requests_total FROM zmeelov_serp_scheduler_google_usage
                WHERE provider=? AND usage_period=? FOR UPDATE
            """, (google_provider, google_usage_period)).fetchone()
            if int(google_row["requests_total"] or 0) >= google_request_limit:
                return False, "google_provider_limit"
        if is_xmlstock and spent + cost_per_request > xmlstock_daily_budget_rub + 1e-9:
            return False, "xmlstock_daily_budget"
        conn.execute("""
            UPDATE zmeelov_serp_scheduler_usage
            SET requests_total=requests_total+1,
                xmlstock_requests=xmlstock_requests+?,
                estimated_cost_rub=estimated_cost_rub+?
            WHERE usage_date=?
        """, (1 if is_xmlstock else 0, cost_per_request if is_xmlstock else 0.0, usage_date))
        if google_provider and google_usage_period and google_request_limit > 0:
            conn.execute("""
                UPDATE zmeelov_serp_scheduler_google_usage
                SET requests_total=requests_total+1
                WHERE provider=? AND usage_period=?
            """, (google_provider, google_usage_period))
        if google_provider == "serpapi" and google_daily_request_limit > 0:
            conn.execute("""
                UPDATE zmeelov_serp_scheduler_google_usage
                SET requests_total=requests_total+1
                WHERE provider=? AND usage_period=?
            """, (f"{google_provider}_daily", usage_date))
    return True, "reserved"


def _latest_snapshot_map(db_path: str | Path) -> dict[str, str]:
    from publishing.store import connect

    ensure_neon_serp_schema(db_path)
    with connect(db_path) as conn:
        rows = conn.execute("""
            SELECT target_key, MAX(captured_at) AS last_checked
            FROM zmeelov_serp_snapshots GROUP BY target_key
        """).fetchall()
    return {
        str(row["target_key"]): str(row["last_checked"] or "")
        for row in rows
    }


def _snapshot_report_details(db_path: str | Path, snapshot_id: str) -> dict[str, Any]:
    from publishing.store import connect

    with connect(db_path) as conn:
        owned = conn.execute("""
            SELECT site_url, position, page_url, result_title
            FROM zmeelov_serp_owned_site_positions
            WHERE snapshot_id=? ORDER BY position, site_url
        """, (snapshot_id,)).fetchall()
        competitors = conn.execute("""
            SELECT domain, position, result_title, result_url
            FROM zmeelov_serp_snapshot_results
            WHERE snapshot_id=? AND result_type='organic' AND is_owned=FALSE
            ORDER BY position LIMIT 5
        """, (snapshot_id,)).fetchall()
    return {
        "owned_sites": [dict(row) for row in owned],
        "top_competitors": [dict(row) for row in competitors],
    }


def _finish_run(
    db_path: str | Path,
    *,
    run_id: str,
    status: str,
    results: list[dict[str, Any]],
    xmlstock_requests: int,
    estimated_cost_rub: float,
) -> dict[str, Any]:
    from publishing.store import connect

    google_provider_requests: dict[str, int] = {}
    for item in results:
        if item.get("attempted") and str(item.get("search_engine") or "").lower() == "google":
            provider = str(item.get("provider") or "google_unknown")
            google_provider_requests[provider] = google_provider_requests.get(provider, 0) + 1
    report = {
        "run_id": run_id,
        "created_at": _now_iso(),
        "status": status,
        "requests_total": len([item for item in results if item.get("attempted")]),
        "xmlstock_requests": xmlstock_requests,
        "google_provider_requests": google_provider_requests,
        "estimated_xmlstock_cost_rub": round(estimated_cost_rub, 6),
        "results": results,
    }
    encoded = json.dumps(report, ensure_ascii=False, default=str)
    with connect(db_path) as conn:
        conn.execute("""
            UPDATE zmeelov_serp_scheduler_runs
            SET status=?, finished_at=?, requests_total=?, xmlstock_requests=?,
                estimated_cost_rub=?, report_json=?
            WHERE run_id=?
        """, (
            status, _now_iso(), report["requests_total"], xmlstock_requests,
            round(estimated_cost_rub, 6), encoded, run_id,
        ))
        conn.execute("""
            INSERT INTO zmeelov_serp_scheduler_reports
                (report_id, run_id, report_type, created_at, report_json)
            VALUES (?, ?, 'cycle', ?, ?)
            ON CONFLICT(report_id) DO NOTHING
        """, (run_id, run_id, report["created_at"], encoded))
    return report


def run_scheduled_cycle(
    db_path: str | Path,
    *,
    secrets: Any = None,
    now: datetime | None = None,
    scan_fn=None,
) -> dict[str, Any]:
    """Run one capped Google/Yandex cycle from the registry mirrored to Neon."""
    from publishing.store import get_database_provider
    from .query_registry import list_query_targets
    from .serp_providers import get_google_provider_name, get_yandex_provider_name
    from .scheduler_alerts import (
        build_periodic_report,
        collect_snapshot_notifications,
        ensure_notification_schema,
        latest_snapshot_id,
        periodic_report_lines,
        record_scheduler_notification,
        send_telegram_digest,
    )
    from .gmail_delivery import send_gmail_digest

    if get_database_provider() != "neon_postgresql":
        raise RuntimeError("Фоновый сбор Змеелова требует подключённую Neon PostgreSQL.")
    source = dict(secrets if secrets is not None else os.environ)
    allow_yandex_search_api = str(source.get("ZMELOV_ALLOW_YANDEX_SEARCH_API") or "").strip().lower() in {"1", "true", "yes"}
    allow_paid_google_api = str(source.get("ZMELOV_ALLOW_PAID_GOOGLE_API") or "").strip().lower() in {"1", "true", "yes"}
    if (
        not allow_paid_google_api
        and not str(source.get("GOOGLE_SERP_PROVIDER") or "").strip()
        and str(source.get("SERPER_API_KEY") or "").strip()
        and str(source.get("SERPAPI_API_KEY") or "").strip()
        and not (
            str(source.get("XMLSTOCK_USER_ID") or "").strip()
            and str(source.get("XMLSTOCK_API_KEY") or "").strip()
        )
    ):
        # Prefer the free SerpApi tier when both keys are present.
        source["GOOGLE_SERP_PROVIDER"] = "serpapi"
    if (
        str(source.get("YANDEX_SERP_PROVIDER") or "").strip().lower() == "yandex_search_api"
        and not allow_yandex_search_api
    ):
        source["YANDEX_SERP_PROVIDER"] = "xmlstock"
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    usage_date, run_id = _slot_key(current)
    settings = scheduler_settings(source)

    _ensure_scheduler_tables(db_path)
    if not _claim_run(db_path, run_id, usage_date):
        return {"status": "already_started", "run_id": run_id}

    try:
        remote_registry = load_scheduler_registry(db_path)
        restore_scheduler_registry(remote_registry, db_path)
        # restore_scheduler_registry translates remote target IDs to local SQLite
        # IDs. Rebuild the registry after restore so assignments and targets use
        # the same local IDs before the worker filters its scan list.
        registry = build_scheduler_registry(db_path)
        try:
            ensure_notification_schema(db_path)
        except Exception:
            # Notifications are best-effort; SERP collection must continue.
            pass
        targets = select_active_assigned_targets(registry, db_path)
        last_checked = _latest_snapshot_map(db_path)
        cycle_request_limit = budget_limited_cycle_request_limit(
            targets, settings, source
        )
        due = select_due_target_groups(targets, last_checked, cycle_request_limit)
        scan = scan_fn or scan_competitor_target
        results: list[dict[str, Any]] = []
        xmlstock_requests = 0
        estimated_cost = 0.0
        xmlstock_block_reason: str | None = None
        xmlstock_budget_blocked = False
        google_blocked_providers: set[str] = set()
        notifications_created: list[dict[str, Any]] = []

        for target in due:
            engine = str(target.get("search_engine") or "").lower()
            yandex_provider = get_yandex_provider_name(source) if engine == "yandex" else None
            google_provider = get_google_provider_name(source) if engine == "google" else None
            is_xmlstock = yandex_provider == "xmlstock" or google_provider == "xmlstock"
            allow_yandex_search_api = str(source.get("ZMELOV_ALLOW_YANDEX_SEARCH_API") or "").strip().lower() in {"1", "true", "yes"}
            if yandex_provider == "yandex_search_api" and not allow_yandex_search_api:
                # The scheduled worker uses XMLstock unless the paid/alternative
                # Yandex Search API fallback is explicitly enabled.
                yandex_provider = "xmlstock"
                is_xmlstock = True
            google_usage_period = None
            google_request_limit = 0
            google_daily_request_limit = 0
            yandex_key_missing = (
                yandex_provider == "xmlstock" and (
                    not str(source.get("XMLSTOCK_USER_ID") or "").strip()
                    or not str(source.get("XMLSTOCK_API_KEY") or "").strip()
                )
            ) or (
                yandex_provider == "yandex_search_api" and (
                    not str(source.get("YANDEX_SEARCH_API_KEY") or "").strip()
                    or not str(source.get("YANDEX_SEARCH_FOLDER_ID") or "").strip()
                )
            )
            if engine == "yandex" and yandex_key_missing:
                event_id = record_scheduler_notification(
                    db_path, run_id=run_id, event_type="xmlstock_credentials_missing",
                    severity="warning",
                    message=(
                        "Для XMLstock не заданы USER ID или API KEY; запросы Яндекса пропущены без обращения к провайдеру."
                        if yandex_provider == "xmlstock"
                        else "Для Yandex Search API не заданы API KEY или Folder ID; запросы Яндекса пропущены."
                    ),
                    payload={"keyword": target.get("keyword", ""), "search_engine": "yandex", "provider": yandex_provider},
                )
                notifications_created.append({"event_id": event_id, "event_type": "xmlstock_credentials_missing"})
                results.append({
                    "attempted": False, "status": "paused_by_configuration",
                    "reason": "missing_yandex_credentials", "target_id": target["target_id"],
                    "keyword": target["keyword"], "search_engine": engine,
                })
                continue
            if google_provider:
                google_key_names = (
                    ("XMLSTOCK_USER_ID", "XMLSTOCK_API_KEY") if google_provider == "xmlstock"
                    else ("SERPER_API_KEY",) if google_provider == "serper"
                    else ("SERPAPI_API_KEY",)
                )
                missing_google_keys = [
                    key_name for key_name in google_key_names
                    if not str(source.get(key_name) or "").strip()
                ]
                if missing_google_keys:
                    event_id = record_scheduler_notification(
                        db_path, run_id=run_id, event_type="google_provider_credentials_missing",
                        severity="warning",
                        message="Для Google не заданы " + ", ".join(missing_google_keys) + "; запрос пропущен без обращения к провайдеру.",
                        payload={"keyword": target.get("keyword", ""), "search_engine": "google"},
                    )
                    notifications_created.append({"event_id": event_id, "event_type": "google_provider_credentials_missing"})
                    results.append({
                        "attempted": False, "status": "paused_by_configuration",
                        "reason": "missing_google_credentials", "target_id": target["target_id"],
                        "keyword": target["keyword"], "search_engine": engine,
                    })
                    continue
                if google_provider == "serper" and (
                    not allow_paid_google_api or settings["serper_total_request_limit"] <= 0
                ):
                    event_id = record_scheduler_notification(
                        db_path, run_id=run_id, event_type="serper_paid_requests_disabled",
                        severity="warning",
                        message=(
                            "Serper — платный провайдер. Расписание не использует его без "
                            "ZMELOV_ALLOW_PAID_GOOGLE_API=true и положительного "
                            "ZMELOV_SERPER_TOTAL_REQUEST_LIMIT."
                        ),
                        payload={
                            "provider": "serper",
                            "dedupe_key": "serper-paid-scheduled-disabled",
                        },
                    )
                    notifications_created.append({"event_id": event_id, "event_type": "serper_paid_requests_disabled"})
                    results.append({
                        "attempted": False, "status": "paused_by_configuration",
                        "reason": "paid_serper_not_approved", "target_id": target["target_id"],
                        "keyword": target["keyword"], "search_engine": engine,
                    })
                    continue
                if google_provider in google_blocked_providers:
                    results.append({
                        "attempted": False, "status": "paused_by_limit",
                        "reason": "google_provider_limit", "target_id": target["target_id"],
                        "keyword": target["keyword"], "search_engine": engine,
                    })
                    continue
                if google_provider == "serper":
                    google_usage_period = "lifetime"
                    google_request_limit = settings["serper_total_request_limit"]
                elif google_provider == "serpapi":
                    google_usage_period = usage_date[:7]
                    google_request_limit = settings["serpapi_monthly_request_limit"]
                    google_daily_request_limit = 8
                # XMLstock is governed by the shared XMLstock daily budget below.
            if is_xmlstock and xmlstock_budget_blocked:
                results.append({
                    "attempted": False,
                    "status": "paused_by_limit",
                    "reason": "xmlstock_daily_budget",
                    "target_id": target["target_id"],
                    "keyword": target["keyword"],
                    "search_engine": engine,
                })
                continue
            if is_xmlstock and xmlstock_block_reason:
                results.append({
                    "attempted": False,
                    "status": "paused_by_xmlstock_provider",
                    "reason": xmlstock_block_reason,
                    "target_id": target["target_id"],
                    "keyword": target["keyword"],
                    "search_engine": engine,
                })
                continue
            xmlstock_cost_per_1000 = (
                settings["xmlstock_google_cost_per_1000_rub"]
                if google_provider == "xmlstock"
                else settings["xmlstock_cost_per_1000_rub"]
            )
            cost_per_request = xmlstock_cost_per_1000 / 1000.0 if is_xmlstock else 0.0
            reserved, reason = _reserve_request(
                db_path,
                usage_date=usage_date,
                is_xmlstock=is_xmlstock,
                cost_per_request=cost_per_request,
                xmlstock_daily_budget_rub=settings["xmlstock_daily_budget_rub"],
                google_provider=google_provider,
                google_usage_period=google_usage_period,
                google_request_limit=google_request_limit,
                google_daily_request_limit=google_daily_request_limit,
            )
            if not reserved:
                results.append({
                    "attempted": False,
                    "status": "paused_by_limit",
                    "reason": reason,
                    "target_id": target["target_id"],
                    "keyword": target["keyword"],
                    "search_engine": engine,
                })
                if reason in {"google_provider_limit", "google_provider_daily_limit"} and google_provider:
                    google_blocked_providers.add(google_provider)
                    is_daily_limit = reason == "google_provider_daily_limit"
                    is_paid_serper_cap = google_provider == "serper"
                    cap_event_type = (
                        "google_provider_daily_limit" if is_daily_limit else
                        "google_provider_request_cap_reached" if is_paid_serper_cap else
                        "google_provider_free_limit_reached"
                    )
                    event_id = record_scheduler_notification(
                        db_path, run_id=run_id,
                        event_type=cap_event_type,
                        severity="warning",
                        message=(
                            f"Достигнут дневной бесплатный лимит {google_provider} для Google; "
                            "остальные запросы этого провайдера в текущем цикле приостановлены."
                            if is_daily_limit else
                            f"Достигнут установленный предел запросов {google_provider}; дальнейшие обращения остановлены."
                            if is_paid_serper_cap else
                            f"Достигнут бесплатный месячный лимит {google_provider} для Google; обращения остановлены."
                        ),
                        payload={
                            "provider": google_provider,
                            "usage_period": usage_date if is_daily_limit else google_usage_period,
                            "request_limit": google_daily_request_limit if is_daily_limit else google_request_limit,
                            "dedupe_key": (
                                f"google-provider-daily-limit|{google_provider}|{usage_date}"
                                if is_daily_limit else
                                f"google-provider-limit|{google_provider}|{google_usage_period}"
                            ),
                        },
                    )
                    notifications_created.append({
                        "event_id": event_id,
                        "event_type": cap_event_type,
                    })
                if reason == "xmlstock_daily_budget":
                    xmlstock_budget_blocked = True
                    event_id = record_scheduler_notification(
                        db_path, run_id=run_id, event_type="xmlstock_budget_reached",
                        severity="warning",
                        message="Достигнут дневной лимит расходов XMLstock; оставшиеся запросы Google и Яндекса приостановлены.",
                        payload={"usage_date": usage_date, "daily_budget_rub": settings["xmlstock_daily_budget_rub"]},
                    )
                    notifications_created.append({"event_id": event_id, "event_type": "xmlstock_budget_reached"})
                continue

            if is_xmlstock:
                xmlstock_requests += 1
                estimated_cost += cost_per_request
            try:
                previous_snapshot = latest_snapshot_id(db_path, target)
            except Exception:
                previous_snapshot = None
            try:
                result = scan(db_path, target, source)
            except Exception as exc:
                stop_reason = xmlstock_stop_reason(exc) if is_xmlstock else None
                try:
                    google_http_status = int(getattr(exc, "http_status", 0) or 0)
                except (TypeError, ValueError):
                    google_http_status = 0
                google_stop = bool(
                    google_provider and (
                        google_http_status in {401, 402, 403, 429}
                        or any(token in str(exc).lower() for token in (
                            "quota", "credits", "credit", "unauthorized", "forbidden",
                            "limit", "run out", "out of searches", "searches remaining",
                        ))
                    )
                )
                if google_stop:
                    google_blocked_providers.add(google_provider)
                    event_id = record_scheduler_notification(
                        db_path, run_id=run_id, event_type="google_provider_error",
                        severity="warning",
                        message=f"Google-провайдер {google_provider} вернул ошибку доступа или лимита; остальные его запросы в этом цикле приостановлены.",
                        payload={
                            "provider": google_provider,
                            "usage_period": google_usage_period,
                            "http_status": getattr(exc, "http_status", None),
                            "error_type": type(exc).__name__,
                            "dedupe_key": f"google-provider-error|{google_provider}|{google_usage_period}",
                        },
                    )
                    notifications_created.append({"event_id": event_id, "event_type": "google_provider_error"})
                if stop_reason:
                    # Provider/account errors should not be repeated for every XMLstock target.
                    xmlstock_block_reason = stop_reason
                    messages = {
                        "insufficient_balance": ("xmlstock_balance_low", "XMLstock сообщил о недостаточном балансе. Остальные запросы XMLstock в этом цикле приостановлены."),
                        "provider_daily_limit": ("xmlstock_provider_limit", "XMLstock сообщил о достижении дневного лимита провайдера. Остальные запросы XMLstock в этом цикле приостановлены."),
                        "invalid_user_id": ("xmlstock_credentials_error", "XMLstock отклонил USER ID. Остальные запросы XMLstock в этом цикле приостановлены."),
                        "invalid_api_key": ("xmlstock_credentials_error", "XMLstock отклонил API KEY. Остальные запросы XMLstock в этом цикле приостановлены."),
                        "provider_rate_limit": ("xmlstock_rate_limit", "XMLstock ограничил частоту запросов. Остальные запросы XMLstock в этом цикле приостановлены."),
                        "provider_unavailable": ("xmlstock_unavailable", "XMLstock временно недоступен. Остальные запросы XMLstock в этом цикле приостановлены."),
                        "no_free_channels": ("xmlstock_unavailable", "У XMLstock нет свободных каналов. Остальные запросы XMLstock в этом цикле приостановлены."),
                    }
                    event_type, message = messages[stop_reason]
                    event_id = record_scheduler_notification(
                        db_path, run_id=run_id, event_type=event_type,
                        severity="warning", message=message,
                        payload={"usage_date": usage_date, "keyword": target.get("keyword", ""), "reason": stop_reason},
                    )
                    notifications_created.append({"event_id": event_id, "event_type": event_type})
                elif not google_stop:
                    event_id = record_scheduler_notification(
                        db_path, run_id=run_id, event_type="serp_scan_error",
                        severity="warning",
                        message=f"Ошибка проверки {engine.upper()} для запроса «{target.get('keyword', '')}» ({type(exc).__name__}).",
                        payload={
                            "usage_date": usage_date,
                            "keyword": target.get("keyword", ""),
                            "region": target.get("location_name", ""),
                            "search_engine": engine,
                            "error_type": type(exc).__name__,
                        },
                    )
                    notifications_created.append({"event_id": event_id, "event_type": "serp_scan_error"})
                results.append({
                    "attempted": True,
                    "status": "error",
                    "target_id": target["target_id"],
                    "business_slug": target.get("business_slug", ""),
                    "keyword": target["keyword"],
                    "region": target["location_name"],
                    "search_engine": engine,
                    "provider": "xmlstock_yandex" if is_xmlstock else (
                        f"{google_provider}_google" if google_provider else "yandex_search_api"
                    ),
                    "error": f"{type(exc).__name__}: {str(exc)[:240]}",
                })
                continue

            scan_status = str(result.get("status") or "success")
            sync_statuses = [
                str((result.get("neon_sync") or {}).get("status") or "").lower(),
                str((result.get("neon_run_sync") or {}).get("status") or "").lower(),
            ]
            if "error" in sync_statuses and scan_status == "success":
                scan_status = "partial"
                event_id = record_scheduler_notification(
                    db_path, run_id=run_id, event_type="neon_history_sync_error",
                    severity="warning",
                    message=f"Снимок {engine.upper()} сохранён локально, но не синхронизирован с Neon.",
                    payload={
                        "keyword": target.get("keyword", ""),
                        "region": target.get("location_name", ""),
                        "search_engine": engine,
                    },
                )
                notifications_created.append({"event_id": event_id, "event_type": "neon_history_sync_error"})
            results.append({
                "attempted": True,
                "status": scan_status,
                "target_id": target["target_id"],
                "business_slug": target.get("business_slug", ""),
                "keyword": target["keyword"],
                "region": target["location_name"],
                "search_engine": engine,
                "provider": "xmlstock_yandex" if is_xmlstock else (
                    f"{google_provider}_google" if google_provider else "yandex_search_api"
                ),
                "snapshot_id": result.get("snapshot_id", ""),
                "organic_count": int(result.get("organic_count") or 0),
                "ad_count": int(result.get("ad_count") or 0),
                "neon_sync": result.get("neon_sync") or {},
                "neon_run_sync": result.get("neon_run_sync") or {},
                "error": "",
            })
            if result.get("snapshot_id"):
                try:
                    results[-1].update(_snapshot_report_details(db_path, str(result["snapshot_id"])))
                except Exception as detail_exc:
                    results[-1]["report_details_error"] = type(detail_exc).__name__
                if "error" not in sync_statuses:
                    try:
                        notifications_created.extend(collect_snapshot_notifications(
                            db_path,
                            run_id=run_id,
                            target=target,
                            previous_snapshot_id=previous_snapshot,
                            current_snapshot_id=str(result["snapshot_id"]),
                            competitor_shift_threshold=settings["competitor_alert_min_shift"],
                        ))
                    except Exception as alert_exc:
                        results[-1]["notification_error"] = type(alert_exc).__name__

        attempted = [item for item in results if item.get("attempted")]
        errors = sum(1 for item in attempted if item.get("status") == "error")
        partials = sum(1 for item in attempted if item.get("status") == "partial")
        paused = any(item.get("status", "").startswith("paused_by_") for item in results)
        status = "error" if attempted and errors == len(attempted) else (
            "partial" if errors or partials or paused else "success"
        )
        report = _finish_run(
            db_path, run_id=run_id, status=status, results=results,
            xmlstock_requests=xmlstock_requests, estimated_cost_rub=estimated_cost,
        )
        report["targets_available"] = len(targets)
        report["targets_selected"] = len(due)
        report["max_requests_per_cycle_effective"] = cycle_request_limit
        report["daily_limit_reached"] = False
        report["xmlstock_budget_reached"] = xmlstock_budget_blocked
        report["checks_per_day"] = settings["checks_per_day"]
        from .budget_planner import calculate_monitoring_plan
        yandex_xmlstock_rate = (
            settings["xmlstock_cost_per_1000_rub"]
            if get_yandex_provider_name(source) == "xmlstock" else 0.0
        )
        google_xmlstock_rate = (
            settings["xmlstock_google_cost_per_1000_rub"]
            if get_google_provider_name(source) == "xmlstock" else 0.0
        )
        report["monitoring_plan"] = calculate_monitoring_plan(
            targets, [], [], checks_per_day=settings["checks_per_day"],
            yandex_cost_per_1000_rub=yandex_xmlstock_rate,
            google_cost_per_1000_rub=google_xmlstock_rate,
            approved_daily_budget_rub=settings["xmlstock_daily_budget_rub"],
            assignments_available=False,
        )
        report["notifications_created"] = sum(1 for item in notifications_created if item.get("event_id"))

        periodic_reports: list[dict[str, Any]] = []
        periodic_report_errors: list[str] = []
        local_now = current.astimezone(MOSCOW)

        def try_build_periodic_report(period_type: str) -> dict[str, Any] | None:
            try:
                return build_periodic_report(
                    db_path, period_type=period_type, end_date=usage_date
                )
            except Exception as periodic_exc:
                periodic_report_errors.append(
                    f"{period_type}:{type(periodic_exc).__name__}"
                )
                return None

        if run_id.endswith("-21"):
            daily = try_build_periodic_report("daily")
            if daily:
                periodic_reports.append(daily)
            if local_now.weekday() == 0:
                weekly = try_build_periodic_report("weekly")
                if weekly:
                    periodic_reports.append(weekly)

        # Editorial publishing is independently gated by a dedicated flag and
        # repository-scoped token. Missing configuration never blocks SERP scans.
        try:
            from .seo_editorial import maybe_publish_due_article
            editorial_publication = maybe_publish_due_article(source, now=current)
        except Exception as editorial_exc:
            editorial_publication = {
                "status": "error",
                "error_type": type(editorial_exc).__name__,
                "message": "Автопубликация новости не выполнена; SERP-цикл продолжен.",
            }

        extra_lines: list[str] = []
        for periodic in periodic_reports:
            extra_lines.extend(periodic_report_lines(periodic))
        if editorial_publication.get("status") == "published" or (
            editorial_publication.get("status") == "verification_pending"
            and editorial_publication.get("title")
        ):
            extra_lines.append(
                "Новости Армавиртелеремонта: "
                + str(editorial_publication.get("status"))
                + " · " + str(editorial_publication.get("title") or editorial_publication.get("article_url") or "")
            )
        elif editorial_publication.get("status") == "error":
            extra_lines.append("Автопубликация новости завершилась ошибкой; SERP-мониторинг продолжен.")
        try:
            gmail_delivery = send_gmail_digest(
                db_path, env=source, extra_lines=extra_lines
            )
        except Exception as delivery_exc:
            gmail_delivery = {
                "status": "error",
                "error_type": type(delivery_exc).__name__,
            }

        # Telegram is the fallback when Gmail is not configured or delivery fails.
        if gmail_delivery.get("status") not in {"sent", "nothing_to_send"}:
            try:
                telegram_delivery = send_telegram_digest(
                    db_path, env=source, extra_lines=extra_lines
                )
            except Exception as delivery_exc:
                telegram_delivery = {
                    "status": "error",
                    "error_type": type(delivery_exc).__name__,
                }
        else:
            telegram_delivery = {
                "status": "skipped",
                "reason": "gmail_primary",
            }

        # Refresh report payloads after email/Telegram delivery status has been updated.
        if run_id.endswith("-21"):
            daily = try_build_periodic_report("daily")
            if daily:
                periodic_reports = [item for item in periodic_reports if item.get("report_type") != "daily"]
                periodic_reports.append(daily)
            if local_now.weekday() == 0:
                weekly = try_build_periodic_report("weekly")
                if weekly:
                    periodic_reports = [item for item in periodic_reports if item.get("report_type") != "weekly"]
                    periodic_reports.append(weekly)

        report["periodic_reports"] = [
            {"report_id": item["report_id"], "report_type": item["report_type"]}
            for item in periodic_reports
        ]
        report["gmail_delivery"] = gmail_delivery
        report["telegram_delivery"] = telegram_delivery
        report["periodic_report_errors"] = periodic_report_errors
        report["editorial_publication"] = editorial_publication
        encoded = json.dumps(report, ensure_ascii=False, default=str)
        from publishing.store import connect
        try:
            with connect(db_path) as conn:
                conn.execute(
                    "UPDATE zmeelov_serp_scheduler_runs SET report_json=? WHERE run_id=?",
                    (encoded, run_id),
                )
                conn.execute(
                    "UPDATE zmeelov_serp_scheduler_reports SET report_json=? WHERE report_id=?",
                    (encoded, run_id),
                )
        except Exception as metadata_exc:
            # The core run record was already persisted by _finish_run.
            # A secondary metadata update must not turn a successful scan into an error.
            report["report_metadata_persistence_error"] = type(metadata_exc).__name__
        return report
    except Exception as exc:
        from publishing.store import connect
        with connect(db_path) as conn:
            conn.execute("""
                UPDATE zmeelov_serp_scheduler_runs
                SET status='error', finished_at=?, report_json=?
                WHERE run_id=?
            """, (
                _now_iso(),
                json.dumps({"error": f"{type(exc).__name__}: {str(exc)[:240]}"}, ensure_ascii=False),
                run_id,
            ))
        raise


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Yandex Cloud Function entry point for a Timer trigger."""
    import os
    with tempfile.TemporaryDirectory(prefix="zmeelov-serp-") as temp_dir:
        db_path = Path(temp_dir) / "zmeelov-worker.sqlite3"
        result = run_scheduled_cycle(db_path, secrets=os.environ)
    return {
        "statusCode": 200,
        "body": json.dumps(result, ensure_ascii=False, default=str),
    }
