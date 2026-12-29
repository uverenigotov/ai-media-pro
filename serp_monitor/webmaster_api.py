"""Read-only Yandex Webmaster API v4 client for Zmeelov."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen


WEBMASTER_API_BASE = "https://api.webmaster.yandex.net/v4"


class YandexWebmasterError(RuntimeError):
    """Sanitized Webmaster API error; never includes the OAuth token."""


@dataclass(frozen=True)
class YandexWebmasterConfig:
    token: str
    timeout: float = 20.0

    @classmethod
    def from_env(cls, secrets: Any | None = None) -> "YandexWebmasterConfig | None":
        secret_token = ""
        if secrets is not None:
            try:
                secret_token = str(secrets.get("YANDEX_WEBMASTER_TOKEN", "") or "").strip()
            except Exception:
                secret_token = ""
        token = os.getenv("YANDEX_WEBMASTER_TOKEN", "").strip() or secret_token
        return cls(token=token) if token else None


class YandexWebmasterClient:
    """Read-only client for verified hosts, index summary and organic queries."""

    def __init__(self, config: YandexWebmasterConfig) -> None:
        if not config.token.strip():
            raise ValueError("Не задан OAuth-токен Яндекс Вебмастера.")
        self._token = config.token
        self._timeout = float(config.timeout)

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{WEBMASTER_API_BASE}{path}"
        if params:
            query = urlencode({key: value for key, value in params.items() if value is not None})
            if query:
                url = f"{url}?{query}"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        request = Request(
            url,
            data=data,
            headers={
                "Authorization": f"OAuth {self._token}",
                "Accept": "application/json",
                "Content-Type": "application/json; charset=utf-8",
            },
            method=method.upper(),
        )
        try:
            with urlopen(request, timeout=self._timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except (TypeError, ValueError):
                parsed = {}
            message = str(
                parsed.get("error_message") or parsed.get("error_code") or
                "Ошибка API Яндекс Вебмастера."
            ) if isinstance(parsed, dict) else "Ошибка API Яндекс Вебмастера."
            raise YandexWebmasterError(f"HTTP {exc.code}: {message}") from None
        except (URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", None)
            raise YandexWebmasterError(
                f"Не удалось связаться с API Яндекс Вебмастера: {reason or 'сетевая ошибка'}"
            ) from None
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            raise YandexWebmasterError("API Яндекс Вебмастера вернул некорректный JSON.") from None
        if not isinstance(payload, dict):
            raise YandexWebmasterError("API Яндекс Вебмастера вернул неожиданный формат ответа.")
        return payload

    def get_user(self) -> dict[str, Any]:
        return self._request_json("GET", "/user")

    def get_hosts(self, user_id: str | int) -> list[dict[str, Any]]:
        clean_id = str(user_id or "").strip()
        if not clean_id.isdigit():
            raise ValueError("ID пользователя Яндекс Вебмастера должен состоять только из цифр.")
        payload = self._request_json("GET", f"/user/{clean_id}/hosts")
        hosts = payload.get("hosts") or []
        if not isinstance(hosts, list):
            raise YandexWebmasterError("Вебмастер вернул некорректный список сайтов.")
        return [host for host in hosts if isinstance(host, dict)]

    @staticmethod
    def find_host(hosts: list[dict[str, Any]], domain: str) -> dict[str, Any] | None:
        """Return the matching host record, including Yandex's verified flag."""
        raw_domain = str(domain or "").strip().lower()
        clean_domain = (urlsplit(raw_domain).hostname or raw_domain).removeprefix("www.")
        if not clean_domain:
            return None
        for host in hosts:
            raw_candidate = str(host.get("ascii_host_url") or host.get("host_url") or "").strip().lower()
            candidate = (urlsplit(raw_candidate).hostname or raw_candidate)
            candidate = candidate.split("/")[0].split(":")[0].removeprefix("www.")
            if candidate == clean_domain:
                return host
        return None

    @staticmethod
    def find_host_id(hosts: list[dict[str, Any]], domain: str) -> str | None:
        """Backward-compatible host ID lookup, regardless of verification state."""
        host = YandexWebmasterClient.find_host(hosts, domain)
        return (str(host.get("host_id") or "") or None) if host else None

    def get_host_summary(self, user_id: str | int, host_id: str) -> dict[str, Any]:
        clean_user = str(user_id or "").strip()
        if not clean_user.isdigit() or not str(host_id or "").strip():
            raise ValueError("Нужны корректные ID пользователя и сайта Вебмастера.")
        return self._request_json(
            "GET", f"/user/{clean_user}/hosts/{host_id}/summary"
        )

    def get_popular_search_queries(
        self,
        user_id: str | int,
        host_id: str,
        *,
        date_from: str | None = None,
        date_to: str | None = None,
        order_by: str = "TOTAL_SHOWS",
        query_indicator: str = "TOTAL_SHOWS",
        limit: int = 500,
        offset: int = 0,
    ) -> dict[str, Any]:
        clean_user = str(user_id or "").strip()
        if not clean_user.isdigit() or not str(host_id or "").strip():
            raise ValueError("Нужны корректные ID пользователя и сайта Вебмастера.")
        if order_by not in {"TOTAL_SHOWS", "TOTAL_CLICKS"}:
            raise ValueError("Сортировка должна быть TOTAL_SHOWS или TOTAL_CLICKS.")
        if query_indicator not in {
            "TOTAL_SHOWS", "TOTAL_CLICKS", "AVG_SHOW_POSITION", "AVG_CLICK_POSITION"
        }:
            raise ValueError("Недопустимый показатель поисковых запросов Вебмастера.")
        if not 1 <= int(limit) <= 500 or int(offset) < 0:
            raise ValueError("Лимит должен быть 1–500, смещение — не меньше 0.")
        params = {
            "order_by": order_by,
            "query_indicator": query_indicator,
            "date_from": date_from,
            "date_to": date_to,
            "limit": int(limit),
            "offset": int(offset),
        }
        return self._request_json(
            "GET",
            f"/user/{clean_user}/hosts/{host_id}/search-queries/popular",
            params=params,
        )

    def get_query_analytics(
        self,
        user_id: str | int,
        host_id: str,
        *,
        offset: int = 0,
        limit: int = 500,
        device_type_indicator: str = "ALL",
        search_location: str = "WEB_LOCATION",
        text_indicator: str = "QUERY",
    ) -> dict[str, Any]:
        clean_user = str(user_id or "").strip()
        if not clean_user.isdigit() or not str(host_id or "").strip():
            raise ValueError("Нужны корректные ID пользователя и сайта Вебмастера.")
        if not 1 <= int(limit) <= 500 or int(offset) < 0:
            raise ValueError("Лимит должен быть 1–500, смещение — не меньше 0.")
        if device_type_indicator not in {"ALL", "DESKTOP", "MOBILE_AND_TABLET", "MOBILE", "TABLET"}:
            raise ValueError("Недопустимый тип устройства Вебмастера.")
        if search_location not in {"WEB_LOCATION", "ALL_LOCATIONS", "ALL_LOCATIONS_ORGANIC"}:
            raise ValueError("Недопустимый тип поискового размещения.")
        if text_indicator not in {"QUERY", "URL"}:
            raise ValueError("text_indicator должен быть QUERY или URL.")
        body = {
            "offset": int(offset),
            "limit": int(limit),
            "device_type_indicator": device_type_indicator,
            "search_location": search_location,
            "text_indicator": text_indicator,
        }
        return self._request_json(
            "POST",
            f"/user/{clean_user}/hosts/{host_id}/query-analytics/list",
            body=body,
        )
