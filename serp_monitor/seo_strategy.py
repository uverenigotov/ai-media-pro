"""Business SEO strategy for owned-site visibility; deterministic and evidence-based."""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit


TARGET_OWNED_RESULTS_IN_TOP10 = 2
PREFERRED_OWNED_POSITIONS = (2, 3)


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def _is_owned(row: Mapping[str, Any]) -> bool:
    value = row.get("is_owned")
    return value is True or value == 1 or str(value or "").strip().lower() in {"true", "1", "yes"}


def _owned_site_key(row: Mapping[str, Any]) -> str:
    site_id = row.get("site_id")
    if site_id not in (None, ""):
        return "site:" + str(site_id)
    value = _clean(row.get("url"))
    try:
        host = (urlsplit(value if "://" in value else "https://" + value).hostname or "").lower()
    except ValueError:
        host = ""
    if host.startswith("www."):
        host = host[4:]
    return "domain:" + host if host else "url:" + value


def _is_assisted(row: Mapping[str, Any]) -> bool:
    source = _clean(row.get("source") or row.get("method")).lower()
    reliability = _clean(row.get("rank_reliability")).lower()
    return (
        "chatgpt" in source
        or "assisted" in source
        or "unverified_assistant" in reliability
    )


def build_owned_visibility_strategy(
    serp_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Evaluate the latest measured snapshot per search target against the 2nd/3rd-place goal.

    A first-place result is always considered better than the preferred 2nd/3rd-place
    benchmark; the strategy never recommends moving a #1 result down.
    """
    grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for raw in serp_rows:
        row = dict(raw)
        if _is_assisted(row):
            continue
        try:
            position = int(row.get("position"))
        except (TypeError, ValueError):
            continue
        if position < 1:
            continue
        target_key = (
            row.get("business_id"),
            row.get("target_id"),
            _clean(row.get("keyword")).casefold(),
            _clean(row.get("region")).casefold(),
            _clean(row.get("search_engine")).lower(),
        )
        grouped[target_key].append(row)

    opportunities: list[dict[str, Any]] = []
    for key, rows in grouped.items():
        snapshots: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            snapshot_key = (
                _clean(row.get("checked_at")),
                _clean(row.get("snapshot_id")),
            )
            snapshots[snapshot_key].append(row)
        if not snapshots:
            continue
        latest_key = max(snapshots)
        latest_rows = snapshots[latest_key]
        unique: dict[str, dict[str, Any]] = {}
        for row in latest_rows:
            url = _clean(row.get("url"))
            if not url:
                continue
            site_key = _owned_site_key(row)
            current = unique.get(site_key)
            if current is None or int(row["position"]) < int(current["position"]):
                unique[site_key] = row
        ranked = sorted(unique.values(), key=lambda row: (int(row["position"]), _clean(row.get("url"))))
        top10 = [
            row for row in ranked
            if int(row["position"]) <= 10 and _is_owned(row)
        ]
        positions = [int(row["position"]) for row in top10]
        has_preferred_pair = 2 in positions and 3 in positions
        if len(top10) >= TARGET_OWNED_RESULTS_IN_TOP10 and has_preferred_pair:
            status = "target_positions_achieved"
            action = "Сохранить качество страниц и продолжить контроль; не менять страницы, уже занимающие более высокие позиции."
            priority = "P3"
        elif len(top10) >= TARGET_OWNED_RESULTS_IN_TOP10:
            status = "two_owned_sites_in_top10"
            action = "Сравнить две собственные страницы с результатами между ними и выше; улучшать релевантность и полезность без искусственного изменения уже более высокой позиции."
            priority = "P2"
        elif len(top10) == 1:
            status = "one_owned_site_in_top10"
            action = "Найти вторую подходящую собственную страницу этого же проекта, проверить её индексируемость и соответствие отдельному поисковому интенту; не создавать дублирующую страницу ради второй позиции."
            priority = "P1"
        else:
            status = "no_owned_site_in_top10"
            action = "Проверить индексирование, соответствие посадочной страницы интенту, технический аудит и конкурентные страницы; подготовить конкретные SEO-изменения для подтверждения владельцем."
            priority = "P1"
        opportunities.append({
            "business_id": key[0],
            "target_id": key[1],
            "keyword": _clean(latest_rows[0].get("keyword")),
            "region": _clean(latest_rows[0].get("region")),
            "search_engine": _clean(latest_rows[0].get("search_engine")).lower(),
            "checked_at": latest_key[0],
            "owned_top10_count": len(top10),
            "owned_positions": positions,
            "owned_urls": [_clean(row.get("url")) for row in top10],
            "status": status,
            "priority": priority,
            "recommended_action": action,
            "preferred_positions": list(PREFERRED_OWNED_POSITIONS),
            "evidence_type": "latest_provider_measured_snapshot",
        })

    opportunities.sort(
        key=lambda item: (
            {"no_owned_site_in_top10": 0, "one_owned_site_in_top10": 1,
             "two_owned_sites_in_top10": 2, "target_positions_achieved": 3}.get(item["status"], 4),
            item["keyword"].casefold(),
            item["search_engine"],
        )
    )
    counts = {
        "queries_analyzed": len(opportunities),
        "queries_with_two_owned_sites_top10": sum(
            1 for item in opportunities if item["owned_top10_count"] >= 2
        ),
        "queries_with_preferred_positions_2_3": sum(
            1 for item in opportunities if item["status"] == "target_positions_achieved"
        ),
        "queries_with_one_owned_site_top10": sum(
            1 for item in opportunities if item["status"] == "one_owned_site_in_top10"
        ),
        "queries_without_owned_sites_top10": sum(
            1 for item in opportunities if item["status"] == "no_owned_site_in_top10"
        ),
    }
    return {
        "goal": (
            "По каждому релевантному запросу стремиться к присутствию минимум двух "
            "подтверждённых собственных результатов в ТОП-10, ориентир — позиции 2 и 3. "
            "Позицию №1 не ухудшать ради формального достижения пары 2/3."
        ),
        "target_owned_results_in_top10": TARGET_OWNED_RESULTS_IN_TOP10,
        "preferred_positions": list(PREFERRED_OWNED_POSITIONS),
        "metrics": counts,
        "opportunities": opportunities,
        "limitations": [
            "Учитываются только собственные домены, подтверждённые реестром выбранного бизнес-проекта.",
            "Учитывается только последний снимок провайдера; ChatGPT-assisted наблюдения исключены.",
            "Две страницы должны отвечать разным полезным интентам; создание дублей и искусственная каннибализация запрещены.",
            "Позиции не гарантируются: изменения выполняются по подтверждённым данным и проверяются последующими замерами.",
        ],
    }
