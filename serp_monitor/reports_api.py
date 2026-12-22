"""Read-only Yandex Direct Reports API v5 client for Zmeelov.

This module requests campaign performance statistics only. It never mutates
campaigns, ads, bids, budgets, or account balance.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


REPORTS_API_URL = "https://api.direct.yandex.com/json/v501/reports"


class YandexDirectReportError(RuntimeError):
    """Sanitized Reports API error; never includes the OAuth token."""

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        request_id: str | None = None,
        api_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.request_id = request_id
        self.api_code = api_code


@dataclass(frozen=True)
class YandexDirectReport:
    """One Reports API response; pending reports can be requested again."""

    status: int
    columns: tuple[str, ...] = ()
    rows: tuple[dict[str, str], ...] = ()
    retry_in: int | None = None
    reports_in_queue: int | None = None
    request_id: str | None = None

    @property
    def is_ready(self) -> bool:
        return self.status == 200


def _validate_date(value: str, field_name: str) -> str:
    clean = str(value or "").strip()
    try:
        parsed = date.fromisoformat(clean)
    except ValueError:
        raise ValueError(f"{field_name}: укажите дату в формате YYYY-MM-DD.") from None
    if parsed.isoformat() != clean:
        raise ValueError(f"{field_name}: укажите дату в формате YYYY-MM-DD.")
    return clean


def parse_report_tsv(raw: str) -> tuple[tuple[str, ...], tuple[dict[str, str], ...]]:
    """Parse a TSV report with column names, preserving values as strings."""
    text = str(raw or "").lstrip("\ufeff")
    parsed = list(csv.reader(io.StringIO(text), delimiter="\t"))
    if not parsed:
        return (), ()
    columns = tuple(cell.strip() for cell in parsed[0])
    rows: list[dict[str, str]] = []
    for values in parsed[1:]:
        if not values or (len(values) == 1 and not values[0].strip()):
            continue
        if len(values) != len(columns):
            # Ignore a trailing summary line or malformed row rather than
            # silently shifting values into the wrong columns.
            continue
        rows.append(dict(zip(columns, values)))
    return columns, tuple(rows)


class YandexDirectReportsClient:
    """Read-only Reports API client using an existing Direct OAuth config."""

    def __init__(self, config: Any, *, timeout: float | None = None) -> None:
        token = str(getattr(config, "token", "") or "").strip()
        if not token:
            raise ValueError("Не задан OAuth-токен Яндекс.Директа.")
        self._token = token
        self._client_login = str(getattr(config, "client_login", "") or "").strip() or None
        self._timeout = float(timeout if timeout is not None else getattr(config, "timeout", 20.0))

    def _post_report(self, payload: dict[str, Any]) -> YandexDirectReport:
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept-Language": "ru",
            "Content-Type": "application/json; charset=utf-8",
            "processingMode": "auto",
            "returnMoneyInMicros": "false",
            "skipReportHeader": "true",
            "skipReportSummary": "true",
        }
        if self._client_login:
            headers["Client-Login"] = self._client_login
        request = Request(
            REPORTS_API_URL,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urlopen(request, timeout=self._timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
                status = int(getattr(response, "status", 200) or 200)
                response_headers = response.headers
        except HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            response_headers = exc.headers or {}
            try:
                body = json.loads(raw)
            except (TypeError, ValueError):
                body = {}
            error = body.get("error", {}) if isinstance(body, dict) else {}
            message = str(
                error.get("error_detail")
                or error.get("error_string")
                or "Ошибка Reports API Яндекс.Директа."
            )
            raise YandexDirectReportError(
                message,
                http_status=exc.code,
                request_id=response_headers.get("RequestId"),
                api_code=error.get("error_code"),
            ) from None
        except (URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", None)
            raise YandexDirectReportError(
                f"Не удалось связаться с Reports API Яндекс.Директа: {reason or 'сетевая ошибка'}"
            ) from None

        request_id = response_headers.get("RequestId")
        retry_header = response_headers.get("retryIn")
        queue_header = response_headers.get("reportsInQueue")
        try:
            retry_in = int(retry_header) if retry_header else None
        except (TypeError, ValueError):
            retry_in = None
        try:
            reports_in_queue = int(queue_header) if queue_header else None
        except (TypeError, ValueError):
            reports_in_queue = None

        if status in (201, 202):
            return YandexDirectReport(
                status=status,
                retry_in=retry_in,
                reports_in_queue=reports_in_queue,
                request_id=request_id,
            )
        if status != 200:
            raise YandexDirectReportError(
                f"Неожиданный HTTP-статус Reports API: {status}.",
                http_status=status,
                request_id=request_id,
            )
        columns, rows = parse_report_tsv(raw)
        return YandexDirectReport(
            status=status,
            columns=columns,
            rows=rows,
            request_id=request_id,
        )

    def get_campaign_statistics(
        self,
        *,
        date_from: str,
        date_to: str,
        campaign_ids: list[str] | tuple[str, ...] | None = None,
        page_limit: int = 10000,
        include_vat: bool = True,
        report_name: str | None = None,
    ) -> YandexDirectReport:
        """Get campaign/day statistics. A 201/202 result means retry later.

        The exact same request parameters must be used when checking a queued
        offline report, as required by Yandex Direct Reports API.
        """
        start = _validate_date(date_from, "Начальная дата")
        end = _validate_date(date_to, "Конечная дата")
        if start > end:
            raise ValueError("Начальная дата не может быть позже конечной.")
        if not isinstance(page_limit, int) or not 1 <= page_limit <= 100000:
            raise ValueError("page_limit должен быть целым числом от 1 до 100000.")

        selection: dict[str, Any] = {"DateFrom": start, "DateTo": end}
        clean_ids = [str(item).strip() for item in (campaign_ids or []) if str(item).strip()]
        if clean_ids:
            if any(not item.isdigit() for item in clean_ids):
                raise ValueError("ID кампаний должны состоять только из цифр.")
            selection["Filter"] = [{
                "Field": "CampaignId",
                "Operator": "IN",
                "Values": list(dict.fromkeys(clean_ids)),
            }]

        name = str(report_name or f"AI_MEDIA_PRO_Zmeelov_{start}_{end}").strip()
        if not name:
            raise ValueError("Укажите название отчета.")
        payload = {
            "params": {
                "SelectionCriteria": selection,
                "FieldNames": [
                    "Date", "CampaignId", "CampaignName",
                    "Impressions", "Clicks", "Cost", "Ctr", "AvgCpc",
                ],
                "Page": {"Limit": page_limit},
                "OrderBy": [
                    {"Field": "Date", "SortOrder": "ASCENDING"},
                    {"Field": "CampaignId", "SortOrder": "ASCENDING"},
                ],
                "ReportName": name,
                "ReportType": "CUSTOM_REPORT",
                "DateRangeType": "CUSTOM_DATE",
                "Format": "TSV",
                "IncludeVAT": "YES" if include_vat else "NO",
            }
        }
        return self._post_report(payload)


    def get_search_query_statistics(
        self,
        *,
        date_from: str,
        date_to: str,
        campaign_ids: list[str] | tuple[str, ...] | None = None,
        goal_ids: list[str] | tuple[str, ...] | None = None,
        page_limit: int = 100000,
        include_vat: bool = True,
        report_name: str | None = None,
    ) -> YandexDirectReport:
        """Get search queries with click, spend and Metrica conversion metrics.

        Uses SEARCH_QUERY_PERFORMANCE_REPORT. When goal_ids are supplied,
        Yandex returns goal-specific metric columns named with goal IDs and
        the default attribution model. A 201/202 response must be retried
        with exactly the same arguments.
        """
        start = _validate_date(date_from, "Начальная дата")
        end = _validate_date(date_to, "Конечная дата")
        if start > end:
            raise ValueError("Начальная дата не может быть позже конечной.")
        if not isinstance(page_limit, int) or not 1 <= page_limit <= 100000:
            raise ValueError("page_limit должен быть целым числом от 1 до 100000.")

        selection: dict[str, Any] = {"DateFrom": start, "DateTo": end}
        clean_ids = [str(item).strip() for item in (campaign_ids or []) if str(item).strip()]
        if clean_ids:
            if any(not item.isdigit() for item in clean_ids):
                raise ValueError("ID кампаний должны состоять только из цифр.")
            selection["Filter"] = [{
                "Field": "CampaignId",
                "Operator": "IN",
                "Values": list(dict.fromkeys(clean_ids)),
            }]

        clean_goals = list(dict.fromkeys(
            str(item).strip() for item in (goal_ids or []) if str(item).strip()
        ))
        if len(clean_goals) > 10:
            raise ValueError("Можно указать не более 10 целей Яндекс Метрики.")
        if any(not item.isdigit() for item in clean_goals):
            raise ValueError("ID целей Яндекс Метрики должны состоять только из цифр.")

        name = str(
            report_name or f"AI_MEDIA_PRO_Zmeelov_SearchQueries_{start}_{end}"
        ).strip()
        if clean_goals:
            goals_fingerprint = hashlib.sha256(
                ",".join(clean_goals).encode("ascii")
            ).hexdigest()[:12]
            name = f"{name[:220]}_G_{goals_fingerprint}"
        if not name:
            raise ValueError("Укажите название отчета.")

        # When Goals is supplied, Yandex replaces aggregate conversion
        # fields with goal- and attribution-specific names. The default
        # attribution model is LC, so request those exact column names.
        conversion_fields = (
            [
                f"{metric}_{goal_id}_LC"
                for goal_id in clean_goals
                for metric in (
                    "Conversions", "ConversionRate", "CostPerConversion",
                    "Revenue", "GoalsRoi",
                )
            ]
            if clean_goals
            else [
                "Conversions", "ConversionRate", "CostPerConversion",
                "Revenue", "GoalsRoi",
            ]
        )
        params: dict[str, Any] = {
            "SelectionCriteria": selection,
            "FieldNames": [
                "Date", "CampaignId", "CampaignName",
                "AdGroupId", "AdGroupName", "Query",
                "Impressions", "Clicks", "Cost", "Ctr", "AvgCpc",
                *conversion_fields,
            ],
            "Page": {"Limit": page_limit},
            "OrderBy": [
                {"Field": "Clicks", "SortOrder": "DESCENDING"},
                {"Field": "Cost", "SortOrder": "DESCENDING"},
            ],
            "ReportName": name,
            "ReportType": "SEARCH_QUERY_PERFORMANCE_REPORT",
            "DateRangeType": "CUSTOM_DATE",
            "Format": "TSV",
            "IncludeVAT": "YES" if include_vat else "NO",
        }
        if clean_goals:
            params["Goals"] = clean_goals

        return self._post_report({"params": params})
