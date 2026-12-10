"""Read-only VK API connection check for AI MEDIA PRO Social Connector.

This adapter verifies the configured user token and can pin the check to the
intended VK profile. It does not publish posts or send messages.
"""
from __future__ import annotations

import json
import os
from typing import Any, Callable
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DEFAULT_API_VERSION = "5.199"


class VkAdapterError(RuntimeError):
    """Safe, user-displayable VK connection error."""


def _secret_value(name: str) -> str:
    value = os.getenv(name, "").strip()
    if value:
        return value
    try:
        import streamlit as st
        return str(st.secrets.get(name, "")).strip()
    except Exception:
        return ""


def is_vk_configured() -> bool:
    """Return whether the dedicated VK token exists; do not make a request."""
    return bool(_secret_value("SOCIAL_CONNECTOR_VK_ACCESS_TOKEN"))


def _api_call(
    method: str,
    params: dict[str, Any],
    *,
    token: str,
    api_version: str,
    opener: Callable[..., Any] | None = None,
) -> Any:
    body = urlencode({**params, "access_token": token, "v": api_version}).encode("utf-8")
    request = Request(
        f"https://api.vk.com/method/{method}",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        send = opener or urlopen
        with send(request, timeout=15) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, URLError, TimeoutError, ValueError) as exc:
        raise VkAdapterError(
            "Не удалось связаться с VK API. Проверьте соединение и настройки приложения."
        ) from exc

    if not isinstance(payload, dict):
        raise VkAdapterError("VK API вернул некорректный ответ.")
    error = payload.get("error")
    if isinstance(error, dict):
        code = error.get("error_code")
        if code == 5:
            message = "VK отклонил токен: он недействителен или истёк."
        elif code in {7, 15}:
            message = "VK не разрешил проверку: у токена недостаточно прав или нет доступа к объекту."
        elif code == 29:
            message = "VK ограничил частоту запросов. Повторите проверку позже."
        else:
            message = "VK не подтвердил подключение. Проверьте токен, версию API и права доступа."
        raise VkAdapterError(message)
    if "response" not in payload:
        raise VkAdapterError("VK API не вернул данные для проверки подключения.")
    return payload["response"]


def _first_object(value: Any) -> dict[str, Any] | None:
    if isinstance(value, list):
        value = value[0] if value else None
    return value if isinstance(value, dict) else None


def verify_vk_connection(
    *,
    token: str | None = None,
    group_id: str | None = None,
    expected_user_id: str | None = None,
    api_version: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Perform an explicit read-only VK API check; never publishes or messages."""
    access_token = (token or _secret_value("SOCIAL_CONNECTOR_VK_ACCESS_TOKEN")).strip()
    if not access_token:
        raise VkAdapterError(
            "VK не настроен: добавьте SOCIAL_CONNECTOR_VK_ACCESS_TOKEN в секреты приложения."
        )

    selected_group = (group_id or _secret_value("SOCIAL_CONNECTOR_VK_GROUP_ID")).strip()
    expected_id = (
        expected_user_id or _secret_value("SOCIAL_CONNECTOR_VK_EXPECTED_USER_ID")
    ).strip()
    version = (api_version or _secret_value("SOCIAL_CONNECTOR_VK_API_VERSION") or DEFAULT_API_VERSION).strip()

    if selected_group:
        raw = _api_call(
            "groups.getById",
            {"group_id": selected_group},
            token=access_token,
            api_version=version,
            opener=opener,
        )
        account = _first_object(raw)
        account_type = "community"
    else:
        raw = _api_call(
            "users.get",
            {"fields": "screen_name"},
            token=access_token,
            api_version=version,
            opener=opener,
        )
        account = _first_object(raw)
        account_type = "user"

    if not account:
        raise VkAdapterError("VK подтвердил запрос, но не вернул сведения об аккаунте.")

    account_id = str(account.get("id") or "")
    if expected_id and not selected_group and account_id != expected_id:
        raise VkAdapterError(
            "VK-токен относится не к выбранному профилю Parfilov Tu (ID 69001940). "
            "Проверка остановлена; публикация не выполнялась."
        )

    name = " ".join(
        part for part in (str(account.get("first_name") or "").strip(), str(account.get("last_name") or "").strip())
        if part
    )
    if account_type == "community":
        name = str(account.get("name") or "").strip()
    return {
        "account_type": account_type,
        "account_id": account.get("id"),
        "account_name": name,
        "screen_name": account.get("screen_name") or "",
        "api_version": version,
        "can_publish": False,
    }
