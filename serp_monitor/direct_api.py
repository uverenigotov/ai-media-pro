"""Yandex Direct API v5 client for Zmeelov with a narrowly scoped confirmed update.

The first write operation changes only a campaign name after explicit confirmation.
No ad, bid, budget, or account-balance mutation methods are implemented.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


DIRECT_API_BASE = "https://api.direct.yandex.com/json/v501"


class YandexDirectAPIError(RuntimeError):
    """Sanitized API/network error; never includes the OAuth token."""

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
class YandexDirectConfig:
    token: str
    client_login: str | None = None
    timeout: float = 20.0

    @classmethod
    def from_env(cls, secrets: Any | None = None) -> "YandexDirectConfig | None":
        # Environment variables take precedence; Streamlit Secrets are supported too.
        secret_token = ""
        secret_login = ""
        if secrets is not None:
            try:
                # Support both the legacy GitHub/Streamlit secret name and
                # the canonical name. Prefer the canonical value if both exist.
                secret_token = (
                    str(secrets.get("YANDEX_DIRECT_TOKEN", "") or "").strip()
                    or str(secrets.get("SERP_YANDEX_DIRECT_TOKEN", "") or "").strip()
                )
                secret_login = str(secrets.get("YANDEX_DIRECT_CLIENT_LOGIN", "") or "").strip()
            except Exception:
                secret_token = ""
                secret_login = ""
        token = (
            os.getenv("YANDEX_DIRECT_TOKEN", "").strip()
            or os.getenv("SERP_YANDEX_DIRECT_TOKEN", "").strip()
            or secret_token
        )
        if not token:
            return None
        client_login = os.getenv("YANDEX_DIRECT_CLIENT_LOGIN", "").strip() or secret_login or None
        return cls(token=token, client_login=client_login)


def is_archived_campaign(campaign: dict[str, Any]) -> bool:
    """Return True when the Direct API marks a campaign as archived."""
    return str(campaign.get("State") or "").strip().upper() == "ARCHIVED"


class YandexDirectClient:
    """API client with read methods and an explicitly confirmed campaign-name update."""

    def __init__(self, config: YandexDirectConfig) -> None:
        if not config.token.strip():
            raise ValueError("Не задан OAuth-токен Яндекс.Директа.")
        self._config = config

    def _post(self, service: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{DIRECT_API_BASE}/{service.lower()}"
        headers = {
            "Authorization": f"Bearer {self._config.token}",
            "Accept-Language": "ru",
            "Content-Type": "application/json; charset=utf-8",
        }
        if self._config.client_login:
            headers["Client-Login"] = self._config.client_login
        request = Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urlopen(request, timeout=self._config.timeout) as response:
                raw = response.read().decode("utf-8")
                request_id = response.headers.get("RequestId")
        except HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            request_id = exc.headers.get("RequestId") if exc.headers else None
            try:
                body = json.loads(raw)
            except (TypeError, ValueError):
                body = {}
            error = body.get("error", {}) if isinstance(body, dict) else {}
            message = str(error.get("error_detail") or error.get("error_string") or "Ошибка HTTP API Яндекс.Директа.")
            raise YandexDirectAPIError(
                message,
                http_status=exc.code,
                request_id=request_id,
                api_code=error.get("error_code"),
            ) from None
        except (URLError, TimeoutError, OSError) as exc:
            # Do not expose request headers or credential-bearing objects.
            reason = getattr(exc, "reason", None)
            safe_reason = str(reason or "сетевая ошибка")
            raise YandexDirectAPIError(
                f"Не удалось связаться с API Яндекс.Директа: {safe_reason}"
            ) from None

        try:
            body = json.loads(raw)
        except (TypeError, ValueError):
            raise YandexDirectAPIError(
                "API Яндекс.Директа вернул некорректный JSON.",
                request_id=request_id,
            ) from None
        if not isinstance(body, dict):
            raise YandexDirectAPIError(
                "API Яндекс.Директа вернул неожиданный формат ответа.",
                request_id=request_id,
            )
        error = body.get("error")
        if error:
            error = error if isinstance(error, dict) else {}
            message = str(error.get("error_detail") or error.get("error_string") or "Ошибка API Яндекс.Директа.")
            raise YandexDirectAPIError(
                message,
                request_id=request_id,
                api_code=error.get("error_code"),
            )
        return body

    def get_campaigns(self) -> list[dict[str, Any]]:
        """Read campaign identifiers, names, states and statuses only."""
        body = self._post(
            "campaigns",
            {
                "method": "get",
                "params": {
                    "SelectionCriteria": {},
                    "FieldNames": ["Id", "Name", "State", "Status"],
                },
            },
        )
        result = body.get("result") or {}
        campaigns = result.get("Campaigns") or []
        if not isinstance(campaigns, list):
            raise YandexDirectAPIError("В ответе API отсутствует корректный список кампаний.")
        return [item for item in campaigns if isinstance(item, dict)]

    def update_campaign_name(
        self,
        campaign_id: str | int,
        new_name: str,
        *,
        confirmed: bool = False,
        campaign_state: str | None = None,
    ) -> dict[str, Any]:
        """Update only a campaign name through Campaigns.update.

        A positive confirmation flag is mandatory. This first write operation
        deliberately excludes budgets, bids, strategies, ads, and account funds.
        """
        if confirmed is not True:
            raise ValueError("Для изменения кампании требуется отдельное подтверждение пользователя.")
        if str(campaign_state or "").strip().upper() == "ARCHIVED":
            raise ValueError("Нельзя изменить заархивированную кампанию Яндекс.Директа. Она доступна только для просмотра.")
        clean_id = str(campaign_id or "").strip()
        if not clean_id.isdigit():
            raise ValueError("ID кампании должен состоять только из цифр.")
        clean_name = str(new_name or "").strip()
        if not clean_name:
            raise ValueError("Новое название кампании не может быть пустым.")
        if len(clean_name) > 255:
            raise ValueError("Название кампании не должно превышать 255 символов.")

        body = self._post(
            "campaigns",
            {
                "method": "update",
                "params": {
                    "Campaigns": [
                        {
                            "Id": int(clean_id),
                            "Name": clean_name,
                        }
                    ]
                },
            },
        )
        result = body.get("result") or {}
        update_results = result.get("UpdateResults") or []
        if not isinstance(update_results, list) or not update_results:
            raise YandexDirectAPIError("Яндекс.Директ не вернул результат изменения кампании.")
        # Yandex Direct returns ActionResult.Id only when the operation has no
        # errors. For a single-campaign request, an error result can therefore
        # be present without Id; inspect that result before reporting it missing.
        matching = next(
            (
                value for value in update_results
                if isinstance(value, dict) and str(value.get("Id", "")) == clean_id
            ),
            None,
        )
        if matching is None and len(update_results) == 1 and isinstance(update_results[0], dict):
            matching = update_results[0]
        if matching is None:
            raise YandexDirectAPIError(
                "Яндекс.Директ вернул ответ без однозначного результата для выбранной кампании."
            )

        errors = matching.get("Errors") or []
        if errors:
            first_error = errors[0] if isinstance(errors[0], dict) else {}
            code = first_error.get("Code")
            message = str(
                first_error.get("Message")
                or first_error.get("Details")
                or "Яндекс.Директ отклонил изменение кампании."
            )
            details = str(first_error.get("Details") or "").strip()
            parts = [f"Изменение отклонено: {message}"]
            if code is not None:
                parts.append(f"Код ошибки: {code}")
            if details and details != message:
                parts.append(f"Подробности: {details}")
            raise YandexDirectAPIError(" ".join(parts), api_code=code if isinstance(code, int) else None)

        if str(matching.get("Id", "")) != clean_id:
            raise YandexDirectAPIError(
                "Яндекс.Директ не вернул ID кампании и не сообщил причину отказа."
            )
        return matching

