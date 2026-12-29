"""Safe, explicit refresh of Yandex Direct search-query analytics.

This module only reads Reports API data and stores immutable report snapshots.
It never changes campaigns, bids, budgets, ads, strategies, or account settings.
"""
from __future__ import annotations

from typing import Any, Iterable

from .reports_api import YandexDirectReportsClient
from .store import save_report_snapshot


def parse_goal_ids(value: str | Iterable[str] | None) -> list[str]:
    """Normalize comma/semicolon-separated numeric Metrica goal IDs."""
    if value is None:
        return []
    raw_values = value.replace(";", ",").split(",") if isinstance(value, str) else list(value)
    result: list[str] = []
    for raw in raw_values:
        clean = str(raw or "").strip()
        if not clean:
            continue
        if not clean.isdigit():
            raise ValueError("ID целей Яндекс Метрики должны состоять только из цифр.")
        if clean not in result:
            result.append(clean)
    if len(result) > 10:
        raise ValueError("Можно указать не более 10 целей Яндекс Метрики.")
    return result


def refresh_search_query_report(
    db_path: str,
    direct_config: Any,
    *,
    campaign_ids: Iterable[str],
    date_from: str,
    date_to: str,
    goal_ids: str | Iterable[str] | None = None,
    report_name: str | None = None,
) -> dict[str, Any]:
    """Fetch one campaign-scoped search-query report and persist it when ready.

    If Yandex queues the report (HTTP 201/202), return the exact parameters
    needed to retry it. The caller must reuse those parameters unchanged.
    """
    clean_campaign_ids = list(dict.fromkeys(
        str(value).strip() for value in campaign_ids if str(value).strip()
    ))
    if not clean_campaign_ids:
        raise ValueError(
            "Для выбранного проекта не привязана ни одна кампания Яндекс.Директа. "
            "Сначала сопоставьте кампанию с Армавиртелеремонтом в реестре Змеелова."
        )
    if any(not value.isdigit() for value in clean_campaign_ids):
        raise ValueError("ID кампаний Яндекс.Директа должны состоять только из цифр.")

    clean_goals = parse_goal_ids(goal_ids)
    name = str(report_name or (
        f"AI_MEDIA_PRO_Zmeelov_SearchQueries_{date_from}_{date_to}_"
        f"{'_'.join(clean_campaign_ids)}"
    )).strip()
    params = {
        "date_from": str(date_from),
        "date_to": str(date_to),
        "campaign_ids": clean_campaign_ids,
        "goal_ids": clean_goals or None,
        "report_name": name,
    }
    report = YandexDirectReportsClient(direct_config).get_search_query_statistics(**params)
    if not report.is_ready:
        return {
            "status": "pending",
            "retry_in": report.retry_in,
            "reports_in_queue": report.reports_in_queue,
            "request_id": report.request_id,
            "pending_params": params,
            "rows_count": 0,
        }

    snapshot_id = save_report_snapshot(
        db_path,
        date_from=params["date_from"],
        date_to=params["date_to"],
        rows=report.rows,
        report_name=params["report_name"],
        campaign_ids=clean_campaign_ids,
        request_id=report.request_id,
    )
    return {
        "status": "saved",
        "snapshot_id": snapshot_id,
        "request_id": report.request_id,
        "rows_count": len(report.rows),
        "pending_params": None,
        "goal_ids": clean_goals,
        "campaign_ids": clean_campaign_ids,
    }


def retry_search_query_report(
    db_path: str,
    direct_config: Any,
    pending_params: dict[str, Any],
) -> dict[str, Any]:
    """Retry a queued report with the exact parameter set returned earlier."""
    if not isinstance(pending_params, dict):
        raise ValueError("Параметры отложенного отчёта повреждены.")
    required = {"date_from", "date_to", "campaign_ids", "goal_ids", "report_name"}
    if set(pending_params) != required:
        raise ValueError("Набор параметров отложенного отчёта изменился; запросите новый отчёт.")
    return refresh_search_query_report(
        db_path,
        direct_config,
        campaign_ids=pending_params["campaign_ids"],
        date_from=pending_params["date_from"],
        date_to=pending_params["date_to"],
        goal_ids=pending_params["goal_ids"],
        report_name=pending_params["report_name"],
    )
