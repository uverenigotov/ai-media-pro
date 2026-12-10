"""Read-only VK API connection check for AI MEDIA PRO Social Connector.

This adapter does not publish posts. It verifies a configured VK access token
using users.get, or groups.getById when a community ID is configured.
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
    # Current VK API uses api.vk.ru and the Bearer authorization header.
    # Keep the token out of the request body and URL.
    body = urlencode({**params, "v": api_version}).encode("utf-8")
    request = Request(
        f"https://api.vk.ru/method/{method}",
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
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
    api_version: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Perform an explicit read-only VK API check; never publishes content."""
    access_token = (token or _secret_value("SOCIAL_CONNECTOR_VK_ACCESS_TOKEN")).strip()
    if not access_token:
        raise VkAdapterError(
            "VK не настроен: добавьте SOCIAL_CONNECTOR_VK_ACCESS_TOKEN в секреты приложения."
        )

    selected_group = (group_id or _secret_value("SOCIAL_CONNECTOR_VK_GROUP_ID")).strip()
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
        account_type = "user_or_service"

    if not account:
        raise VkAdapterError("VK подтвердил запрос, но не вернул сведения об аккаунте.")

    # This Social Connector is configured for the user's Parfilov Tu profile.
    # A token for another VK account must not be reported as a successful connection.
    if account_type == "user_or_service":
        expected_user_id = (
            _secret_value("SOCIAL_CONNECTOR_VK_EXPECTED_USER_ID") or "69001940"
        )
        if str(account.get("id") or "") != expected_user_id:
            raise VkAdapterError(
                "Токен VK действителен, но относится не к профилю Parfilov Tu "
                f"(ожидаемый ID {expected_user_id}). Проверьте, под каким аккаунтом "
                "вы проходили авторизацию VK ID."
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



def _community_token(token: str | None = None) -> str:
    """Read the dedicated community token; never reuse the personal-profile token."""
    value = (token or _secret_value("SOCIAL_CONNECTOR_VK_COMMUNITY_TOKEN")).strip()
    if not value:
        raise VkAdapterError(
            "Не задан отдельный токен сообщества: добавьте "
            "SOCIAL_CONNECTOR_VK_COMMUNITY_TOKEN в секреты приложения."
        )
    return value


def is_vk_community_configured() -> bool:
    """Return whether the dedicated community token exists; do not make a request."""
    return bool(_secret_value("SOCIAL_CONNECTOR_VK_COMMUNITY_TOKEN"))


def _community_from_response(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict) and isinstance(raw.get("groups"), list):
        return _first_object(raw["groups"])
    return _first_object(raw)


def start_vk_community_longpoll_session(
    *,
    token: str | None = None,
    group_id: str | None = None,
    group_domain: str | None = None,
    api_version: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Resolve the configured community and create an in-memory Bots Long Poll session.

    The returned session contains a temporary Long Poll key. Keep it in server-side
    session state only; never display it, log it, or persist it as an app secret.
    """
    access_token = _community_token(token)
    selected_group = (group_id or _secret_value("SOCIAL_CONNECTOR_VK_COMMUNITY_ID")).strip()
    selected_domain = (
        group_domain or _secret_value("SOCIAL_CONNECTOR_VK_GROUP_DOMAIN") or "ai_vk_media"
    ).strip()
    version = (
        api_version
        or _secret_value("SOCIAL_CONNECTOR_VK_API_VERSION")
        or DEFAULT_API_VERSION
    ).strip()

    if selected_group:
        lookup_params = {"group_id": selected_group}
    else:
        lookup_params = {"group_ids": selected_domain}

    raw_group = _api_call(
        "groups.getById",
        lookup_params,
        token=access_token,
        api_version=version,
        opener=opener,
    )
    group = _community_from_response(raw_group)
    if not group or not group.get("id"):
        raise VkAdapterError(
            "VK не вернул сообщество. Проверьте адрес сообщества и права токена."
        )

    resolved_group_id = str(group["id"])
    raw_server = _api_call(
        "groups.getLongPollServer",
        {"group_id": resolved_group_id},
        token=access_token,
        api_version=version,
        opener=opener,
    )
    if not isinstance(raw_server, dict):
        raise VkAdapterError("VK не вернул параметры сервера Long Poll.")
    server = str(raw_server.get("server") or "").strip()
    key = str(raw_server.get("key") or "").strip()
    ts = str(raw_server.get("ts") or "").strip()
    if not server or not key or not ts:
        raise VkAdapterError("VK вернул неполные параметры сервера Long Poll.")

    return {
        "group_id": resolved_group_id,
        "group_name": str(group.get("name") or ""),
        "group_domain": str(group.get("screen_name") or selected_domain),
        "server": server,
        "key": key,
        "ts": ts,
        "api_version": version,
    }


def poll_vk_community_longpoll_once(
    session: dict[str, Any],
    *,
    wait: int = 20,
    opener: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    """Poll Bots Long Poll once and return normalized incoming message_new events.

    This is a bounded diagnostic poll, not a persistent background listener.
    The caller must retain the updated session (especially ts) between checks.
    """
    if not isinstance(session, dict) or not all(
        str(session.get(field) or "").strip() for field in ("server", "key", "ts", "group_id")
    ):
        raise VkAdapterError("Сессия Long Poll отсутствует. Запустите подключение заново.")
    if not isinstance(wait, int) or wait < 0 or wait > 25:
        raise VkAdapterError("Для Long Poll допустимо ожидание от 0 до 25 секунд.")

    params = urlencode({
        "act": "a_check",
        "key": str(session["key"]),
        "ts": str(session["ts"]),
        "wait": wait,
    })
    request = Request(
        f"{str(session['server']).rstrip('/')}?{params}",
        headers={"Accept": "application/json"},
        method="GET",
    )
    try:
        send = opener or urlopen
        with send(request, timeout=wait + 10) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, URLError, TimeoutError, ValueError) as exc:
        raise VkAdapterError(
            "Не удалось получить события Long Poll. Проверьте соединение и повторите проверку."
        ) from exc

    if not isinstance(payload, dict):
        raise VkAdapterError("Сервер Long Poll вернул некорректный ответ.")

    failed = payload.get("failed")
    if failed == 1:
        session["ts"] = str(payload.get("ts") or session["ts"])
        return []
    if failed == 2:
        raise VkAdapterError("Ключ сессии Long Poll истёк. Запустите подключение заново.")
    if failed == 3:
        raise VkAdapterError("Состояние Long Poll устарело. Запустите подключение заново.")
    if failed is not None:
        raise VkAdapterError("VK вернул ошибку Long Poll. Запустите подключение заново.")

    if payload.get("ts") is not None:
        session["ts"] = str(payload["ts"])

    normalized: list[dict[str, Any]] = []
    updates = payload.get("updates", [])
    if not isinstance(updates, list):
        return normalized

    for event in updates:
        if not isinstance(event, dict) or event.get("type") != "message_new":
            continue
        obj = event.get("object")
        if not isinstance(obj, dict):
            continue
        message = obj.get("message") if isinstance(obj.get("message"), dict) else obj
        if not isinstance(message, dict) or message.get("out") in (1, "1", True):
            continue
        normalized.append({
            "event_id": str(event.get("event_id") or ""),
            "group_id": event.get("group_id") or session["group_id"],
            "message_id": message.get("id"),
            "from_id": message.get("from_id"),
            "peer_id": message.get("peer_id"),
            "date": message.get("date"),
            "text": str(message.get("text") or ""),
            "attachments": [
                str(item.get("type") or "unknown")
                for item in message.get("attachments", [])
                if isinstance(item, dict)
            ] if isinstance(message.get("attachments"), list) else [],
        })
    return normalized
