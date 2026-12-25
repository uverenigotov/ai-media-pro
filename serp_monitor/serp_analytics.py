"""Read-only comparisons of measured SERP snapshots.

This module never requests SERP data. It compares already stored provider-measured
snapshots and classifies company-owned domains from the complete active site
registry for the target's business, not only the query-specific assignments.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from .snapshot_store import list_all_owned_sites, list_serp_run_journal, list_serp_snapshots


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
    newer_organic_recorded = len(new_all)
    for row in owned_changes:
        old_pos, new_pos = row["old_position"], row["new_position"]
        if old_pos is not None and old_pos <= 10:
            if new_pos is not None and new_pos <= 10:
                row["top10_status"] = "retained"
            elif new_pos is not None and new_pos > 10:
                row["top10_status"] = "left_top10"
            elif newer_organic_recorded >= 10:
                row["top10_status"] = "left_top10"
            else:
                row["top10_status"] = "unknown_incomplete_coverage"
        elif new_pos is not None and new_pos <= 10:
            row["top10_status"] = "entered_top10"
        else:
            row["top10_status"] = "not_in_top10"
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
            "older_snapshot_status": older.get("status"),
            "newer_snapshot_status": newer.get("status"),
            "comparison_uses_complete_snapshots": True,
        },
        "owned_sites": owned_changes,
        "competitors": competitor_changes,
        "new_competitor_domains": [
            row for row in competitor_changes if row["movement"] == "new"
        ],
        "lost_competitor_domains": [
            row for row in competitor_changes if row["movement"] == "lost"
        ],
        "rising_competitors": [row for row in competitor_changes if row["movement"] == "up"],
        "falling_competitors": [row for row in competitor_changes if row["movement"] == "down"],
        "owned_sites_left_top10": [row for row in owned_changes if row["top10_status"] == "left_top10"],
    }




def _classify_event_stream(
    comparisons: list[dict[str, Any]],
    run_journal: list[dict[str, Any]],
    skipped_provider_changes: list[dict[str, Any]],
    measured_snapshot_count: int,
) -> dict[str, Any]:
    """Keep ranking facts separate from collection errors and incomplete captures."""
    facts: list[dict[str, Any]] = []
    for comparison in comparisons:
        evidence = {
            "older_snapshot_id": comparison.get("older_snapshot_id"),
            "newer_snapshot_id": comparison.get("newer_snapshot_id"),
            "older_captured_at": comparison.get("older_captured_at"),
            "newer_captured_at": comparison.get("newer_captured_at"),
            "basis": "two_successful_provider_measured_snapshots",
        }
        competitor_types = {
            "new": "new_competitor",
            "lost": "competitor_disappeared",
            "up": "competitor_position_improved",
            "down": "competitor_position_declined",
        }
        for row in comparison.get("competitors") or []:
            event_type = competitor_types.get(row.get("movement"))
            if not event_type:
                continue
            facts.append({
                "classification": "factual_change",
                "event_type": event_type,
                "subject": row.get("domain", ""),
                "old_position": row.get("old_position"),
                "new_position": row.get("new_position"),
                "is_factual": True,
                **evidence,
            })
        for row in comparison.get("owned_sites") or []:
            movement = row.get("movement")
            if movement in {"up", "down"}:
                facts.append({
                    "classification": "factual_change",
                    "event_type": "owned_site_position_improved" if movement == "up" else "owned_site_position_declined",
                    "subject": row.get("domain") or row.get("site_url", ""),
                    "old_position": row.get("old_position"),
                    "new_position": row.get("new_position"),
                    "is_factual": True,
                    **evidence,
                })
            top10_status = row.get("top10_status")
            if top10_status in {"left_top10", "entered_top10"}:
                facts.append({
                    "classification": "factual_change",
                    "event_type": "owned_site_left_top10" if top10_status == "left_top10" else "owned_site_entered_top10",
                    "subject": row.get("domain") or row.get("site_url", ""),
                    "old_position": row.get("old_position"),
                    "new_position": row.get("new_position"),
                    "is_factual": True,
                    **evidence,
                })

    collection_events: list[dict[str, Any]] = []
    for run in run_journal:
        status = str(run.get("status") or "").lower()
        metadata = run.get("metadata") or {}
        warnings = metadata.get("warnings") or []
        if status == "error":
            event_type = "collection_error"
        elif status == "partial":
            event_type = "incomplete_collection"
        elif warnings:
            event_type = "collection_warning"
        else:
            continue
        collection_events.append({
            "classification": "collection_issue",
            "event_type": event_type,
            "is_factual": False,
            "checked_at": run.get("finished_at") or run.get("started_at"),
            "provider": run.get("provider", ""),
            "http_status": run.get("http_status"),
            "error_type": run.get("error_type", ""),
            "reason": run.get("error_message", ""),
            "warnings": warnings,
            "organic_count": run.get("organic_count", 0),
            "ad_count": run.get("ad_count", 0),
        })

    comparison_note = ""
    if not comparisons:
        if skipped_provider_changes:
            comparison_note = "Сравнение пропущено: между снимками изменился SERP-провайдер. Это не фактическое исчезновение сайтов."
        elif measured_snapshot_count < 2:
            comparison_note = "Недостаточно двух успешных снимков одного провайдера; фактические изменения пока не подтверждены."
        else:
            comparison_note = "Нет сопоставимой пары полных успешных снимков."

    return {
        "factual_changes": facts,
        "collection_issues": collection_events,
        "comparison_note": comparison_note,
        "summary": {
            "factual_change_count": len(facts),
            "collection_issue_count": len(collection_events),
            "collection_error_count": sum(1 for item in collection_events if item["event_type"] == "collection_error"),
            "incomplete_collection_count": sum(1 for item in collection_events if item["event_type"] == "incomplete_collection"),
            "facts_require_complete_provider_measured_pairs": True,
        },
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
    # Only complete successful captures may establish that a domain disappeared.
    # Partial captures are retained in storage and diagnostics, but never treated
    # as proof that an absent competitor or owned site left the visible results.
    snapshots = [row for row in measured_snapshots if row.get("status") == "success"]
    partial_snapshots = [row for row in measured_snapshots if row.get("status") == "partial"]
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

    run_journal: list[dict[str, Any]] = []
    try:
        run_journal = list_serp_run_journal(db_path, target_id, limit=limit)
        run_diagnostics = {
            "runs_total": len(run_journal),
            "success": sum(1 for row in run_journal if row.get("status") == "success"),
            "partial": sum(1 for row in run_journal if row.get("status") == "partial"),
            "error": sum(1 for row in run_journal if row.get("status") == "error"),
            "latest_error": next(
                ({"checked_at": row.get("finished_at") or row.get("started_at"),
                  "provider": row.get("provider"), "error_type": row.get("error_type"),
                  "error_message": row.get("error_message")}
                 for row in run_journal if row.get("status") == "error"),
                None,
            ),
            "source": "serp_run_journal",
        }
    except Exception as exc:
        run_diagnostics = {
            "runs_total": 0, "success": 0, "partial": 0, "error": 0,
            "latest_error": None,
            "journal_read_error": type(exc).__name__,
            "source": "unavailable",
        }

    event_classification = _classify_event_stream(
        comparisons, run_journal, skipped_provider_changes, len(snapshots)
    )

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
        "excluded_partial_snapshots": len(partial_snapshots),
        "collection_diagnostics": run_diagnostics,
        "data_quality": {
            "comparison_basis": "provider_measured_success_only",
            "partial_snapshots_used_for_rank_comparison": 0,
            "failed_snapshots_used_for_rank_comparison": 0,
            "absence_is_treated_as_loss_only_on_complete_successful_snapshots": True,
        },
        "comparisons": comparisons,
        "skipped_comparisons": skipped_provider_changes,
        "event_classification": event_classification,
        "read_only": True,
        "serp_requests_made": 0,
    }
