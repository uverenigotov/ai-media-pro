"""Dynamic Zmeelov coverage and cost forecast; calculation only, no provider calls."""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence


def calculate_monitoring_plan(
    targets: Sequence[Mapping[str, Any]],
    sites: Sequence[Mapping[str, Any]],
    assignments: Sequence[Mapping[str, Any]],
    *,
    checks_per_day: int = 2,
    yandex_cost_per_1000_rub: float = 25.0,
    google_cost_per_1000_rub: float = 25.0,
    approved_daily_budget_rub: float | None = None,
    days_per_month: int = 30,
    assignments_available: bool = True,
) -> dict[str, Any]:
    """Forecast full coverage from unique active targets, not duplicated site links.

    A single SERP request can observe several owned sites in the same project.
    Therefore site assignments determine eligibility, but duplicate assignments
    never multiply the number of paid provider requests.
    """
    checks = max(1, int(checks_per_day))
    days = max(1, int(days_per_month))
    budget_is_unlimited = approved_daily_budget_rub is None
    budget = 0.0 if budget_is_unlimited else max(0.0, float(approved_daily_budget_rub))
    yandex_rate = max(0.0, float(yandex_cost_per_1000_rub)) / 1000.0
    google_rate = max(0.0, float(google_cost_per_1000_rub)) / 1000.0

    active_sites = [
        dict(row) for row in sites
        if bool(row.get("is_active", True)) and bool(row.get("business_active", True))
    ]
    site_by_id = {int(row["site_id"]): row for row in active_sites if row.get("site_id") is not None}
    active_targets = [
        dict(row) for row in targets
        if bool(row.get("is_active")) and bool(row.get("business_active", True))
    ]
    target_by_id = {int(row["target_id"]): row for row in active_targets if row.get("target_id") is not None}

    assigned_site_ids: dict[int, set[int]] = {}
    for row in assignments:
        try:
            target_id = int(row.get("target_id"))
            site_id = int(row.get("site_id"))
        except (TypeError, ValueError):
            continue
        target = target_by_id.get(target_id)
        site = site_by_id.get(site_id)
        if not target or not site:
            continue
        if int(site.get("business_id") or 0) != int(target.get("business_id") or 0):
            continue
        assigned_site_ids.setdefault(target_id, set()).add(site_id)

    if assignments_available:
        eligible_targets = [
            row for row in active_targets
            if int(row.get("target_id") or 0) in assigned_site_ids
        ]
    else:
        # Older installations without site-level assignments still monitor active project targets.
        eligible_targets = active_targets

    active_assigned_site_ids = {
        site_id for site_ids in assigned_site_ids.values() for site_id in site_ids
    }
    per_business: dict[str, dict[str, Any]] = {}
    daily_cost = 0.0
    yandex_targets = google_targets = 0
    for target in eligible_targets:
        engine = str(target.get("search_engine") or "").lower()
        rate = google_rate if engine == "google" else yandex_rate
        daily_cost += rate * checks
        if engine == "google":
            google_targets += 1
        elif engine == "yandex":
            yandex_targets += 1
        slug = str(target.get("business_slug") or target.get("business_name") or "unknown")
        business = per_business.setdefault(slug, {
            "business": str(target.get("business_name") or slug),
            "business_slug": slug,
            "active_targets": 0,
            "google_targets": 0,
            "yandex_targets": 0,
            "daily_requests": 0,
            "daily_cost_rub": 0.0,
        })
        business["active_targets"] += 1
        business["daily_requests"] += checks
        business["daily_cost_rub"] += rate * checks
        if engine == "google":
            business["google_targets"] += 1
        elif engine == "yandex":
            business["yandex_targets"] += 1

    daily_requests = len(eligible_targets) * checks
    monthly_requests = daily_requests * days
    monthly_cost = daily_cost * days
    coverage_percent = (
        100.0 if budget_is_unlimited or daily_cost <= 0
        else min(100.0, budget / daily_cost * 100.0)
    )
    gap = 0.0 if budget_is_unlimited else max(0.0, daily_cost - budget)
    average_cost = daily_cost / daily_requests if daily_requests else 0.0
    affordable_requests = (
        daily_requests if budget_is_unlimited or average_cost <= 0
        else min(daily_requests, math.floor((budget + 1e-9) / average_cost))
    )

    return {
        "active_sites": len(active_sites),
        "assigned_active_sites": len(active_assigned_site_ids),
        "active_targets_registered": len(active_targets),
        "active_targets_in_plan": len(eligible_targets),
        "unassigned_active_targets": max(0, len(active_targets) - len(eligible_targets)),
        "google_targets": google_targets,
        "yandex_targets": yandex_targets,
        "checks_per_day": checks,
        "requests_per_full_cycle": len(eligible_targets),
        "daily_requests_full_coverage": daily_requests,
        "monthly_requests_full_coverage": monthly_requests,
        "daily_cost_rub": round(daily_cost, 6),
        "monthly_cost_rub": round(monthly_cost, 4),
        "approved_daily_budget_rub": None if budget_is_unlimited else round(budget, 6),
        "daily_budget_gap_rub": round(gap, 6),
        "coverage_within_approved_budget_percent": round(coverage_percent, 1),
        "affordable_requests_per_day_estimate": affordable_requests,
        "full_coverage_within_approved_budget": budget_is_unlimited or daily_cost <= budget + 1e-9,
        "per_business": sorted(per_business.values(), key=lambda row: row["business_slug"]),
        "assumption": (
            "Одна проверка поисковой цели может обнаружить несколько собственных сайтов; "
            "сайты не умножают стоимость одного и того же запроса."
        ),
    }
