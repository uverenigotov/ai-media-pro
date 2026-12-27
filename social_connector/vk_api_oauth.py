"""Legacy VK user-token OAuth for API methods that require user authorization.

VK ID OAuth 2.1 is retained for profile identity. Media upload methods require a
VK API user access token; this module obtains that token through VK's documented
server-side Authorization Code flow for an OAuth-capable VK application.
"""
from __future__ import annotations

import json
import secrets
import threading
import time
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from social_connector.vk import (
    DEFAULT_API_VERSION,
    DEFAULT_VK_ID_CLIENT_ID,
    DEFAULT_VK_ID_REDIRECT_URI,
    VkAdapterError,
    _secret_value,
)

VK_API_AUTHORIZE_URL = "https://oauth.vk.com/authorize"
VK_API_TOKEN_URL = "https://oauth.vk.com/access_token"
VK_API_METHOD_URL = "https://api.vk.ru/method"
DEFAULT_VK_API_USER_SCOPE = "photos,video,offline"

_LOCK = threading.RLock()
_PENDING: dict[str, dict[str, Any]] = {}


def vk_api_oauth_config() -> dict[str, str]:
    """Read the separate legacy/API OAuth app credentials from server secrets."""
    return {
        "client_id": (
            _secret_value("SOCIAL_CONNECTOR_VK_API_CLIENT_ID")
            or _secret_value("SOCIAL_CONNECTOR_VK_CLIENT_ID")
            or DEFAULT_VK_ID_CLIENT_ID
        ),
        "client_secret": (
            _secret_value("SOCIAL_CONNECTOR_VK_API_CLIENT_SECRET")
            or _secret_value("SOCIAL_CONNECTOR_VK_CLIENT_SECRET")
        ),
        "redirect_uri": (
            _secret_value("SOCIAL_CONNECTOR_VK_API_REDIRECT_URI")
            or _secret_value("SOCIAL_CONNECTOR_VK_REDIRECT_URI")
            or DEFAULT_VK_ID_REDIRECT_URI
        ),
        "scope": DEFAULT_VK_API_USER_SCOPE,
    }


def is_vk_api_oauth_configured() -> bool:
    config = vk_api_oauth_config()
    return bool(config["client_id"] and config["client_secret"] and config["redirect_uri"].startswith("https://"))


def create_vk_api_authorization() -> dict[str, str]:
    """Create a server-side user OAuth authorization-code request."""
    config = vk_api_oauth_config()
    if not config["client_id"] or not config["client_secret"]:
        raise VkAdapterError(
            "Для авторизации VK API нужны SOCIAL_CONNECTOR_VK_API_CLIENT_ID "
            "и SOCIAL_CONNECTOR_VK_API_CLIENT_SECRET в Streamlit Secrets. "
            "Это реквизиты OAuth-приложения VK, не токен сообщества."
        )
    if not config["redirect_uri"].startswith("https://"):
        raise VkAdapterError("Для авторизации VK API требуется HTTPS redirect URI.")
    state = "vkapi_" + secrets.token_urlsafe(32)
    params = {
        "client_id": config["client_id"],
        "display": "page",
        "redirect_uri": config["redirect_uri"],
        "scope": config["scope"],
        "response_type": "code",
        "v": DEFAULT_API_VERSION,
        "state": state,
    }
    return {
        "state": state,
        "client_id": config["client_id"],
        "client_secret": config["client_secret"],
        "redirect_uri": config["redirect_uri"],
        "scope": config["scope"],
        "authorization_url": f"{VK_API_AUTHORIZE_URL}?{urlencode(params)}",
    }


def store_vk_api_pending_auth(auth_request: dict[str, str], *, ttl_seconds: int = 600) -> None:
    state = str(auth_request.get("state") or "")
    if not state or not auth_request.get("client_id") or not auth_request.get("redirect_uri"):
        raise VkAdapterError("Не удалось сохранить параметры авторизации VK API.")
    with _LOCK:
        now = time.time()
        for key in list(_PENDING):
            if float(_PENDING[key].get("expires_at") or 0) <= now:
                _PENDING.pop(key, None)
        _PENDING[state] = {
            **auth_request,
            "expires_at": now + max(60, min(int(ttl_seconds), 600)),
        }


def consume_vk_api_pending_auth(state: str) -> dict[str, Any] | None:
    if not state:
        return None
    with _LOCK:
        pending = _PENDING.pop(state, None)
    if not pending or float(pending.get("expires_at") or 0) <= time.time():
        return None
    return pending


def exchange_vk_api_code(
    *,
    code: str,
    state: str,
    expected_state: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Exchange a one-use OAuth code; the client secret never leaves the server."""
    if not all((code, state, expected_state, client_id, client_secret, redirect_uri)):
        raise VkAdapterError("VK не вернул все данные авторизации API. Запустите подключение заново.")
    if not secrets.compare_digest(state, expected_state):
        raise VkAdapterError("Проверка state VK API не пройдена. Запрос отклонён.")
    query = urlencode({
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "code": code,
    })
    request = Request(
        f"{VK_API_TOKEN_URL}?{query}",
        headers={"Accept": "application/json"},
        method="GET",
    )
    try:
        with (opener or urlopen)(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise VkAdapterError(
            "VK OAuth не обменял код на пользовательский токен "
            f"(HTTP {exc.code}). Проверьте тип приложения, client_id, client_secret и redirect URI."
        ) from exc
    except (OSError, URLError, TimeoutError, ValueError) as exc:
        raise VkAdapterError("Не удалось связаться с VK OAuth. Повторите подключение позже.") from exc
    if not isinstance(payload, dict) or payload.get("error") or not payload.get("access_token"):
        raise VkAdapterError(
            "VK OAuth не выдал пользовательский API-токен. "
            "Возможно, приложение не поддерживает классический VK API OAuth."
        )
    user_id = payload.get("user_id")
    if user_id is None:
        raise VkAdapterError("VK OAuth выдал токен без ID пользователя. Токен не принят.")
    expires_in = int(payload.get("expires_in") or 0)
    return {
        "access_token": str(payload["access_token"]),
        "user_id": str(user_id),
        "expires_at": time.time() + expires_in if expires_in > 0 else 0,
        "expires_in": expires_in,
        "scope": DEFAULT_VK_API_USER_SCOPE,
        "client_id": str(client_id),
        "redirect_uri": str(redirect_uri),
        "token_type": "vk_api_user",
    }



def get_legacy_vk_api_access_token() -> str:
    """Return the pre-existing VK API user token from Secrets, if configured."""
    return _secret_value("SOCIAL_CONNECTOR_VK_ACCESS_TOKEN")


def is_legacy_vk_api_access_token_configured() -> bool:
    return bool(get_legacy_vk_api_access_token())


def verify_vk_api_user_token(
    tokens: dict[str, Any],
    *,
    expected_user_id: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, str]:
    """Verify the token with users.get and enforce the configured account identity."""
    access_token = str(tokens.get("access_token") or "")
    if not access_token:
        raise VkAdapterError("Нет пользовательского токена VK API.")
    request = Request(
        f"{VK_API_METHOD_URL}/users.get",
        data=urlencode({"v": DEFAULT_API_VERSION}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with (opener or urlopen)(request, timeout=15) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise VkAdapterError(f"VK API не подтвердил пользовательский токен (HTTP {exc.code}).") from exc
    except (OSError, URLError, TimeoutError, ValueError) as exc:
        raise VkAdapterError("Не удалось проверить пользовательский токен VK API.") from exc
    if not isinstance(payload, dict) or payload.get("error"):
        raise VkAdapterError("VK API отклонил пользовательский токен. Проверьте права приложения.")
    users = payload.get("response")
    if not isinstance(users, list) or not users or not isinstance(users[0], dict):
        raise VkAdapterError("VK API не вернул профиль пользователя.")
    user = users[0]
    user_id = str(user.get("id") or "")
    expected = str(
        expected_user_id
        or _secret_value("SOCIAL_CONNECTOR_VK_EXPECTED_USER_ID")
        or "69001940"
    )
    if user_id != expected or str(tokens.get("user_id") or "") != user_id:
        raise VkAdapterError(
            f"Авторизован другой VK-профиль. Для AI MEDIA PRO ожидается пользователь ID {expected}. "
            "Токен не сохранён."
        )
    first_name = str(user.get("first_name") or "").strip()
    last_name = str(user.get("last_name") or "").strip()
    return {
        "account_id": user_id,
        "account_name": " ".join(part for part in (first_name, last_name) if part) or "Профиль VK",
        "screen_name": str(user.get("screen_name") or ""),
        "auth_type": "vk_api_user",
    }
