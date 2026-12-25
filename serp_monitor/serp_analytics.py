"""Read-only comparisons of measured SERP snapshots.

This module never requests SERP data. It compares already stored provider-measured
snapshots and classifies company-owned domains from the complete active site
registry for the target's business, not only the query-specific assignments.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from .snapshot_store import list_all_owned_sites, list_serp_snapshots


def _normalize_domain(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        host = (urlsplit(raw if "://" in raw else f"https://{raw}").hostname or "").rstrip(".")
        host = host.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        return ""
    return host[4:] if host.startswith("www.") else host


def _matches_domain(domain: str, registered_domain: str) -> bool:
    return bool(
        domain and registered_domain
        and (domain == registered_domain or domain.endswith("." + registered_domain))
    )


def _ranked_domains(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return one best organic rank per normalized domain."""
    ranked: dict[str, dict[str, Any]] = {}
    for result in snapshot.get("results") or []:
        if result.get("result_type") != "organic":
            continue
        domain = _normalize_domain(result.get("domain") or result.get("result_url"))
        if not domain:
            continue
        try:
            position = int(result.get("position"))
        except (TypeError, ValueError):
            continue
        if position < 1:
            continue
        current = ranked.get(domain)
        if current is None or position < current["position"]:
            ranked[domain] = {
                "domain": domain,
                "position": position,
                "url": str(result.get("result_url") or ""),
                "title": str(result.get("result_title") or ""),
            }
    return ranked


def _movement(old_position: int | None, new_position: int | None) -> str:
    if old_position is None and new_position is not None:
        return "new"
    if old_position is not None and new_position is None:
        return "lost"
    if old_position is None and new_position is None:
        return "not_found"
    if new_position < old_position:
        return "up"
    if new_position > old_position:
        return "down"
    return "stable"


def _compare_pair(
    older: dict[str, Any],
    newer: dict[str, Any],
    owned_sites: list[dict[str, Any]],
) -> dict[str, Any]:
    old_all = _ranked_domains(older)
    new_all = _ranked_domains(newer)

    def is_owned(domain: str) -> dict[str, Any] | None:
        return next(
            (site for site in owned_sites if _matches_domain(domain, site.get("domain", ""))),
            None,
        )

    old_comp = {d: row for d, row in old_all.items() if not is_owned(d)}
    new_comp = {d: row for d, row in new_all.items() if not is_owned(d)}

    competitor_changes = []
    for domain in sorted(set(old_comp) | set(new_comp)):
        old_row = old_comp.get(domain)
        new_row = new_comp.get(domain)
        old_pos = old_row["position"] if old_row else None
        new_pos = new_row["position"] if new_row else None
        competitor_changes.append({
            "domain": domain,
            "old_position": old_pos,
            "new_position": new_pos,
            "movement": _movement(old_pos, new_pos),
            "delta": (old_pos - new_pos) if old_pos is not None and new_pos is not None else None,
            "title": (new_row or old_row or {}).get("title", ""),
            "url": (new_row or old_row or {}).get("url", ""),
        })

    owned_changes = []
    for site in owned_sites:
        site_id = int(site["site_id"])
        site_domain = str(site.get("domain") or "")
        old_match = next(
            (row for domain, row in old_all.items() if _matches_domain(domain, site_domain)),
            None,
        )
        new_match = next(
            (row for domain, row in new_all.items() if _matches_domain(domain, site_domain)),
            None,
        )
        old_pos = old_match["position"] if old_match else None
        new_pos = new_match["position"] if new_match else None
        owned_changes.append({
            "site_id": site_id,
            "site_url": site.get("url", ""),
            "domain": site_domain,
            "old_position": old_pos,
            "new_position": new_pos,
            "movement": _movement(old_pos, new_pos),
            "delta": (old_pos - new_pos) if old_pos is not None and new_pos is not None else None,
            "result_url": (new_match or old_match or {}).get("url", ""),
        })

    old_meta = older.get("metadata") or {}
    new_meta = newer.get("metadata") or {}
    return {
        "older_snapshot_id": older.get("snapshot_id"),
        "newer_snapshot_id": newer.get("snapshot_id"),
        "older_captured_at": older.get("captured_at"),
        "newer_captured_at": newer.get("captured_at"),
        "provider": newer.get("provider"),
        "search_engine": newer.get("search_engine"),
        "older_status": older.get("status"),
        "newer_status": newer.get("status"),
        "coverage": {
            "older_organic_recorded": len(old_all),
            "newer_organic_recorded": len(new_all),
            "older_organic_declared": older.get("organic_count", 0),
            "newer_organic_declared": newer.get("organic_count", 0),
            "older_ads_recorded": older.get("ad_count", 0),
            "newer_ads_recorded": newer.get("ad_count", 0),
            "older_warnings": old_meta.get("warnings") or [],
            "newer_warnings": new_meta.get("warnings") or [],
            "ads_completeness": "unknown",
        },
        "owned_sites": owned_changes,
        "competitors": competitor_changes,
        "new_competitor_domains": [
            row for row in competitor_changes if row["movement"] == "new"
        ],
        "lost_competitor_domains": [
            row for row in competitor_changes if row["movement"] == "lost"
        ],
    }


def analyze_target_snapshots(
    db_path: str,
    target: dict[str, Any],
    limit: int = 50,
) -> dict[str, Any]:
    """Compare stored provider-measured snapshots for one target, newest first.

    target must contain target_id and business_id. Ownership is checked against
    every active site registered to that business, even if a site is not assigned
    to this particular query. Assistant-imported/unverified snapshots are excluded.
    """
    target_id = int(target["target_id"])
    business_id = int(target["business_id"])
    registered_sites = list_all_owned_sites(db_path, business_id)
    stored_snapshots = list_serp_snapshots(db_path, target_id, limit=limit)
    measured_snapshots = [
        row for row in stored_snapshots
        if row.get("reliability") == "provider_measured"
    ]
    snapshots = [
        row for row in measured_snapshots
        if row.get("status") in {"success", "partial"}
    ]
    excluded_unusable_snapshots = len(measured_snapshots) - len(snapshots)
    snapshots.sort(key=lambda row: str(row.get("captured_at") or ""))

    comparisons = []
    skipped_provider_changes = []
    for index in range(1, len(snapshots)):
        older = snapshots[index - 1]
        newer = snapshots[index]
        if str(older.get("provider") or "") != str(newer.get("provider") or ""):
            skipped_provider_changes.append({
                "older_snapshot_id": older.get("snapshot_id"),
                "newer_snapshot_id": newer.get("snapshot_id"),
                "reason": "provider_changed",
            })
            continue
        comparisons.append(_compare_pair(older, newer, registered_sites))

    return {
        "target_id": target_id,
        "business_id": business_id,
        "query_text": (snapshots[-1].get("query_text") if snapshots else target.get("keyword", "")),
        "own_domain_registry": [
            {
                "site_id": int(site["site_id"]),
                "url": site.get("url", ""),
                "domain": site.get("domain", ""),
                "classification": "owned",
            }
            for site in registered_sites
        ],
        "provider_measured_snapshots": len(snapshots),
        "excluded_unusable_snapshots": excluded_unusable_snapshots,
        "comparisons": comparisons,
        "skipped_comparisons": skipped_provider_changes,
        "read_only": True,
        "serp_requests_made": 0,
    }
