"""Read-only Yandex Metrica API client for Zmeelov."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


METRIKA_API_BASE = "https://api-metrika.yandex.net"


class YandexMetrikaError(RuntimeError):
    """Sanitized Metrica API error; never includes the OAuth token."""


@dataclass(frozen=True)
class YandexMetrikaConfig:
    token: str
    timeout: float = 20.0

    @classmethod
    def from_env(cls, secrets: Any | None = None) -> "YandexMetrikaConfig | None":
        secret_token = ""
        if secrets is not None:
            try:
                secret_token = str(secrets.get("YANDEX_METRIKA_TOKEN", "") or "").strip()
            except Exception:
                secret_token = ""
        token = os.getenv("YANDEX_METRIKA_TOKEN", "").strip() or secret_token
        return cls(token=token) if token else None


def _validate_date(value: str, field_name: str) -> str:
    clean = str(value or "").strip()
    try:
        parsed = date.fromisoformat(clean)
    except ValueError:
        raise ValueError(f"{field_name}: укажите дату в формате YYYY-MM-DD.") from None
    if parsed.isoformat() != clean:
        raise ValueError(f"{field_name}: укажите дату в формате YYYY-MM-DD.")
    return clean


class YandexMetrikaClient:
    """Read-only client for goals and aggregated reports."""

    def __init__(self, config: YandexMetrikaConfig) -> None:
        if not config.token.strip():
            raise ValueError("Не задан OAuth-токен Яндекс Метрики.")
        self._token = config.token
        self._timeout = float(config.timeout)

    def _request_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{METRIKA_API_BASE}{path}"
        if params:
            query = urlencode(
                [(key, value) for key, raw in params.items()
                 for value in (raw if isinstance(raw, (list, tuple)) else [raw])
                 if value is not None],
                doseq=True,
            )
            if query:
                url = f"{url}?{query}"
        request = Request(
            url,
            headers={
                "Authorization": f"OAuth {self._token}",
                "Accept": "application/json",
                "Content-Type": "application/json; charset=utf-8",
            },
            method="GET",
        )
        try:
            with urlopen(request, timeout=self._timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(body)
            except (TypeError, ValueError):
                parsed = {}
            message = str(
                parsed.get("message") or parsed.get("errors") or
                parsed.get("error") or "Ошибка API Яндекс Метрики."
            ) if isinstance(parsed, dict) else "Ошибка API Яндекс Метрики."
            raise YandexMetrikaError(f"HTTP {exc.code}: {message}") from None
        except (URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", None)
            raise YandexMetrikaError(
                f"Не удалось связаться с API Яндекс Метрики: {reason or 'сетевая ошибка'}"
            ) from None
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            raise YandexMetrikaError("API Яндекс Метрики вернул некорректный JSON.") from None
        if not isinstance(payload, dict):
            raise YandexMetrikaError("API Яндекс Метрики вернул неожиданный формат ответа.")
        return payload

    def get_counter_goals(self, counter_id: str | int) -> list[dict[str, Any]]:
        clean_id = str(counter_id or "").strip()
        if not clean_id.isdigit():
            raise ValueError("ID счётчика Яндекс Метрики должен состоять только из цифр.")
        payload = self._request_json(f"/management/v1/counter/{clean_id}/goals")
        goals = payload.get("goals") or []
        if not isinstance(goals, list):
            raise YandexMetrikaError("Метрика вернула некорректный список целей.")
        return [goal for goal in goals if isinstance(goal, dict)]

    def get_report(
        self,
        counter_id: str | int,
        *,
        date_from: str,
        date_to: str,
        metrics: str | Iterable[str],
        dimensions: str | Iterable[str] | None = None,
        filters: str | None = None,
        limit: int = 1000,
        offset: int = 1,
        accuracy: str | None = None,
    ) -> dict[str, Any]:
        clean_id = str(counter_id or "").strip()
        if not clean_id.isdigit():
            raise ValueError("ID счётчика Яндекс Метрики должен состоять только из цифр.")
        start = _validate_date(date_from, "Начальная дата")
        end = _validate_date(date_to, "Конечная дата")
        if start > end:
            raise ValueError("Начальная дата не может быть позже конечной.")
        metric_values = [metrics] if isinstance(metrics, str) else list(metrics)
        dimension_values = (
            [] if dimensions is None else
            [dimensions] if isinstance(dimensions, str) else list(dimensions)
        )
        metric_values = [str(value).strip() for value in metric_values if str(value).strip()]
        dimension_values = [str(value).strip() for value in dimension_values if str(value).strip()]
        if not metric_values or len(metric_values) > 20:
            raise ValueError("Укажите от 1 до 20 метрик Яндекс Метрики.")
        if len(dimension_values) > 10:
            raise ValueError("Можно указать не более 10 группировок Яндекс Метрики.")
        if not 1 <= int(limit) <= 100000:
            raise ValueError("Лимит отчёта должен быть от 1 до 100000.")
        if int(offset) < 1:
            raise ValueError("Смещение отчёта должно быть не меньше 1.")

        params: dict[str, Any] = {
            "ids": clean_id,
            "date1": start,
            "date2": end,
            "metrics": ",".join(metric_values),
            "limit": int(limit),
            "offset": int(offset),
            "lang": "ru",
        }
        if dimension_values:
            params["dimensions"] = ",".join(dimension_values)
        if filters:
            params["filters"] = str(filters)
        if accuracy:
            params["accuracy"] = str(accuracy)
        return self._request_json("/stat/v1/data", params=params)

    @staticmethod
    def goal_metrics(goal_ids: Iterable[str | int]) -> list[str]:
        clean_ids = list(dict.fromkeys(str(value).strip() for value in goal_ids if str(value).strip()))
        if any(not value.isdigit() for value in clean_ids):
            raise ValueError("ID целей Яндекс Метрики должны состоять только из цифр.")
        if len(clean_ids) > 18:
            raise ValueError("Для одного отчёта можно запросить не более 18 целей.")
        return [f"ym:s:goal{goal_id}reaches" for goal_id in clean_ids]
