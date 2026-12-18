"""VK API adapter for read-only checks and explicitly confirmed community posts."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
import threading
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DEFAULT_API_VERSION = "5.199"


class VkAdapterError(RuntimeError):
    """Safe, user-displayable VK connection error."""


def _secret_value(name: str) -> str:
    """Read Streamlit Secrets first; use environment variables only as fallback."""
    try:
        import streamlit as st
        value = st.secrets.get(name)
        if value is not None:
            value = str(value).strip()
            if value:
                return value
    except Exception:
        # Outside Streamlit, or when no secrets.toml is configured.
        pass
    return os.getenv(name, "").strip()


def _http_error_code(exc: HTTPError) -> int | None:
    """Read only the numeric VK error code from an HTTP error response."""
    try:
        payload = json.loads(exc.read().decode("utf-8"))
        error = payload.get("error") if isinstance(payload, dict) else None
        raw_code = error.get("error_code") if isinstance(error, dict) else None
        return int(raw_code) if raw_code is not None else None
    except (AttributeError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
        return None


def _api_error_message(code: int | None, http_status: int | None = None) -> str:
    if code == 5 or http_status == 401:
        return "VK отклонил токен: он недействителен, истёк или не принят для этого метода."
    if code in {7, 15} or http_status == 403:
        return "VK не разрешил запрос: у токена недостаточно прав или нет доступа к объекту."
    if code == 27:
        return "VK запретил этот метод для данного типа токена. Для операции может потребоваться пользовательская авторизация."
    if code == 29 or http_status == 429:
        return "VK ограничил частоту запросов. Повторите проверку позже."
    if http_status is not None and http_status >= 500:
        return "Сервис VK временно недоступен. Повторите запрос позже."
    if http_status is not None:
        return f"VK API вернул HTTP {http_status}. Проверьте настройки приложения и повторите запрос."
    return "VK не подтвердил подключение. Проверьте токен, версию API и права доступа."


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
    except HTTPError as exc:
        code = _http_error_code(exc)
        raise VkAdapterError(_api_error_message(code, exc.code)) from exc
    except (OSError, URLError, TimeoutError, ValueError) as exc:
        raise VkAdapterError(
            "Не удалось связаться с VK API. Проверьте соединение и настройки приложения."
        ) from exc

    if not isinstance(payload, dict):
        raise VkAdapterError("VK API вернул некорректный ответ.")
    error = payload.get("error")
    if isinstance(error, dict):
        code = error.get("error_code")
        try:
            code = int(code) if code is not None else None
        except (TypeError, ValueError):
            code = None
        raise VkAdapterError(_api_error_message(code))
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


def get_vk_community_token_permissions(
    *,
    token: str | None = None,
    api_version: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Read the actual permissions granted to the configured community token.

    VK returns permission names and settings for the token that made this request.
    The token itself is never returned, displayed, or logged.
    """
    access_token = _community_token(token)
    version = (
        api_version
        or _secret_value("SOCIAL_CONNECTOR_VK_API_VERSION")
        or DEFAULT_API_VERSION
    ).strip()
    raw = _api_call(
        "groups.getTokenPermissions",
        {},
        token=access_token,
        api_version=version,
        opener=opener,
    )
    if not isinstance(raw, dict) or not isinstance(raw.get("permissions"), list):
        raise VkAdapterError("VK не вернул список прав токена сообщества.")

    labels = {
        "manage": "Управление сообществом",
        "messages": "Сообщения сообщества",
        "photos": "Фотографии",
        "docs": "Документы",
        "wall": "Стена / публикации",
        "stories": "Истории",
        "video": "Видео",
        "market": "Товары",
    }
    permissions: list[dict[str, Any]] = []
    for item in raw["permissions"]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip().lower()
        if not name:
            continue
        try:
            setting = int(item.get("setting") or 0)
        except (TypeError, ValueError):
            setting = 0
        permissions.append({
            "name": name,
            "label": labels.get(name, name),
            "enabled": setting > 0,
            "setting": setting,
        })
    return {
        "mask": raw.get("mask"),
        "permissions": permissions,
        "api_version": version,
    }


def publish_vk_community_post(
    *,
    message: str,
    token: str | None = None,
    group_id: str | None = None,
    group_domain: str | None = None,
    api_version: str | None = None,
    guid: str | None = None,
    attachments: list[str] | str | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Publish a community wall post with optional media uploaded separately.

    The dedicated community token performs wall.post. Attachments must already
    have been uploaded with a separately authorized user token.
    """
    text = str(message or "").strip()
    if not text:
        raise VkAdapterError("Нельзя отправить пустую публикацию.")
    if len(text) > 4096:
        raise VkAdapterError("Текст публикации превышает ограничение VK в 4096 символов.")

    access_token = _community_token(token)
    version = (
        api_version
        or _secret_value("SOCIAL_CONNECTOR_VK_API_VERSION")
        or DEFAULT_API_VERSION
    ).strip()
    permissions = get_vk_community_token_permissions(
        token=access_token, api_version=version, opener=opener
    )
    if not any(
        item.get("name") == "wall" and item.get("enabled")
        for item in permissions.get("permissions", [])
    ):
        raise VkAdapterError(
            "У токена сообщества нет разрешения «Стена / публикации». "
            "Включите его в настройках API сообщества и проверьте права повторно."
        )

    selected_group = (
        group_id
        or _secret_value("SOCIAL_CONNECTOR_VK_COMMUNITY_ID")
    ).strip()
    selected_domain = (
        group_domain
        or _secret_value("SOCIAL_CONNECTOR_VK_GROUP_DOMAIN")
        or "ai_vk_media"
    ).strip()
    lookup_params = (
        {"group_id": selected_group}
        if selected_group
        else {"group_ids": selected_domain}
    )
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
            "Не удалось определить сообщество VK. Проверьте SOCIAL_CONNECTOR_VK_COMMUNITY_ID "
            "или SOCIAL_CONNECTOR_VK_GROUP_DOMAIN."
        )
    resolved_group_id = int(group["id"])

    raw_post = _api_call(
        "wall.post",
        {
            "owner_id": -resolved_group_id,
            "from_group": 1,
            "message": text,
            "guid": str(guid or secrets.token_urlsafe(24)),
            **({"attachments": ",".join(attachments) if isinstance(attachments, list) else str(attachments)} if attachments else {}),
        },
        token=access_token,
        api_version=version,
        opener=opener,
    )
    if isinstance(raw_post, dict):
        post_id = raw_post.get("post_id") or raw_post.get("id")
    else:
        post_id = raw_post
    if not post_id:
        raise VkAdapterError("VK не вернул идентификатор опубликованной записи.")
    post_id = int(post_id)
    return {
        "group_id": str(resolved_group_id),
        "group_name": str(group.get("name") or ""),
        "post_id": post_id,
        "owner_id": -resolved_group_id,
        "url": f"https://vk.com/wall-{resolved_group_id}_{post_id}",
        "api_version": version,
    }


def _community_from_response(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict) and isinstance(raw.get("groups"), list):
        return _first_object(raw["groups"])
    return _first_object(raw)


def get_vk_community_id(
    *,
    token: str | None = None,
    group_id: str | None = None,
    group_domain: str | None = None,
    api_version: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> str:
    """Resolve the community ID using only the dedicated community token."""
    access_token = _community_token(token)
    selected_group = (group_id or _secret_value("SOCIAL_CONNECTOR_VK_COMMUNITY_ID")).strip()
    selected_domain = (group_domain or _secret_value("SOCIAL_CONNECTOR_VK_GROUP_DOMAIN") or "ai_vk_media").strip()
    version = (api_version or _secret_value("SOCIAL_CONNECTOR_VK_API_VERSION") or DEFAULT_API_VERSION).strip()
    params = {"group_id": selected_group} if selected_group else {"group_ids": selected_domain}
    group = _community_from_response(_api_call("groups.getById", params, token=access_token, api_version=version, opener=opener))
    if not group or not group.get("id"):
        raise VkAdapterError("Не удалось определить сообщество VK для загрузки вложения.")
    return str(group["id"])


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
    except HTTPError as exc:
        if exc.code == 401:
            detail = "VK отклонил запрос Long Poll (HTTP 401)."
        elif exc.code == 403:
            detail = "VK запретил доступ к Long Poll (HTTP 403). Проверьте права сообщества."
        elif exc.code == 429:
            detail = "VK ограничил запросы Long Poll (HTTP 429). Повторите позже."
        elif exc.code >= 500:
            detail = f"Сервис Long Poll временно недоступен (HTTP {exc.code})."
        else:
            detail = f"Сервер Long Poll вернул HTTP {exc.code}."
        raise VkAdapterError(detail) from exc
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


# VK ID OAuth 2.1 + PKCE -----------------------------------------------------

DEFAULT_VK_ID_CLIENT_ID = "54734622"
DEFAULT_VK_ID_REDIRECT_URI = "https://ai-media-pro-integrated-publishing.streamlit.app/"
DEFAULT_VK_ID_SCOPE = "vkid.personal_info photos videos"
VK_ID_OAUTH_URL = "https://id.vk.ru/authorize"
VK_ID_TOKEN_URL = "https://id.vk.ru/oauth2/auth"
VK_ID_USER_INFO_URL = "https://id.vk.ru/oauth2/user_info"

# Short-lived process memory lets the OAuth callback work when the provider
# opens the redirect URI in a new browser tab. Nothing is written to disk.
_VK_ID_LOCK = threading.RLock()
_VK_ID_PENDING_AUTH: dict[str, dict[str, Any]] = {}
_VK_ID_TOKEN_CACHE: dict[str, dict[str, Any]] = {}


def store_vk_id_pending_auth(auth_request: dict[str, str], *, ttl_seconds: int = 600) -> None:
    state = str(auth_request.get("state") or "")
    if not state or not auth_request.get("code_verifier"):
        raise VkAdapterError("Не удалось сохранить параметры безопасного входа VK ID.")
    with _VK_ID_LOCK:
        now = time.time()
        for key in list(_VK_ID_PENDING_AUTH):
            if float(_VK_ID_PENDING_AUTH[key].get("expires_at") or 0) <= now:
                _VK_ID_PENDING_AUTH.pop(key, None)
        _VK_ID_PENDING_AUTH[state] = {
            **auth_request,
            "expires_at": now + max(60, min(int(ttl_seconds), 600)),
        }


def consume_vk_id_pending_auth(state: str) -> dict[str, Any] | None:
    if not state:
        return None
    with _VK_ID_LOCK:
        pending = _VK_ID_PENDING_AUTH.pop(state, None)
    if not pending or float(pending.get("expires_at") or 0) <= time.time():
        return None
    return pending


def store_vk_id_tokens(tokens: dict[str, Any], profile: dict[str, Any]) -> None:
    account_id = str(profile.get("account_id") or "")
    if not account_id or not tokens.get("access_token") or not tokens.get("refresh_token"):
        raise VkAdapterError("Не удалось сохранить подтверждённую сессию VK ID.")
    with _VK_ID_LOCK:
        _VK_ID_TOKEN_CACHE[account_id] = {
            "tokens": dict(tokens),
            "profile": dict(profile),
        }


def get_vk_id_tokens(account_id: str = "69001940") -> dict[str, Any] | None:
    with _VK_ID_LOCK:
        item = _VK_ID_TOKEN_CACHE.get(str(account_id))
        return dict(item["tokens"]) if item else None


def get_vk_id_cached_profile(account_id: str = "69001940") -> dict[str, Any] | None:
    with _VK_ID_LOCK:
        item = _VK_ID_TOKEN_CACHE.get(str(account_id))
        return dict(item["profile"]) if item else None


def clear_vk_id_tokens(account_id: str = "69001940") -> None:
    with _VK_ID_LOCK:
        _VK_ID_TOKEN_CACHE.pop(str(account_id), None)


def vk_id_client_config() -> dict[str, str]:
    """Return public VK ID client configuration; no client secret is used for PKCE."""
    return {
        "client_id": _secret_value("SOCIAL_CONNECTOR_VK_CLIENT_ID") or DEFAULT_VK_ID_CLIENT_ID,
        "redirect_uri": _secret_value("SOCIAL_CONNECTOR_VK_REDIRECT_URI") or DEFAULT_VK_ID_REDIRECT_URI,
        "scope": _secret_value("SOCIAL_CONNECTOR_VK_SCOPE") or DEFAULT_VK_ID_SCOPE,
    }


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def create_vk_id_authorization(*, scope: str | None = None) -> dict[str, str]:
    """Create one-use OAuth state and PKCE values plus the VK ID authorization URL.

    A caller may request a separate, narrower media-consent flow. The resulting
    token is still tied to the verified user's VK ID account.
    """
    config = vk_id_client_config()
    requested_scope = str(scope or " ".join(dict.fromkeys((config["scope"] + " photos videos").split()))).strip()
    redirect_uri = config["redirect_uri"]
    if not redirect_uri.startswith("https://"):
        raise VkAdapterError("Для VK ID требуется HTTPS redirect URI.")
    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(32)
    params = {
        "response_type": "code",
        "client_id": config["client_id"],
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": requested_scope,
    }
    return {
        "state": state,
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
        "client_id": config["client_id"],
        "scope": requested_scope,
        "authorization_url": f"{VK_ID_OAUTH_URL}?{urlencode(params)}",
    }


def _oauth_post(
    query: dict[str, str],
    body: dict[str, str],
    *,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    url = f"{VK_ID_TOKEN_URL}?{urlencode(query)}"
    request = Request(
        url,
        data=urlencode(body).encode("utf-8"),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        send = opener or urlopen
        with send(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        if exc.code in {401, 403}:
            detail = "VK ID отклонил авторизацию или обмен токена. Проверьте настройки приложения и начните вход заново."
        elif exc.code == 429:
            detail = "VK ID временно ограничил запросы. Повторите вход позже."
        elif exc.code >= 500:
            detail = f"Сервис VK ID временно недоступен (HTTP {exc.code}). Повторите вход позже."
        else:
            detail = f"VK ID вернул HTTP {exc.code} при обмене токена. Проверьте настройки приложения."
        raise VkAdapterError(detail) from exc
    except (OSError, URLError, TimeoutError, ValueError) as exc:
        raise VkAdapterError("VK ID не ответил на запрос авторизации. Повторите вход позже.") from exc
    if not isinstance(payload, dict):
        raise VkAdapterError("VK ID вернул некорректный ответ авторизации.")
    if payload.get("error"):
        # Do not expose raw provider payloads, codes, or tokens in the UI.
        raise VkAdapterError("VK ID отклонил авторизацию или обмен токена. Начните вход заново.")
    return payload


def exchange_vk_id_code(
    *,
    code: str,
    device_id: str,
    state: str,
    expected_state: str,
    code_verifier: str,
    client_id: str | None = None,
    redirect_uri: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Exchange one authorization code using PKCE; state is checked before use."""
    if not code or not device_id or not state or not expected_state or not code_verifier:
        raise VkAdapterError("VK ID вернул неполные данные. Запустите авторизацию заново.")
    if not secrets.compare_digest(state, expected_state):
        raise VkAdapterError("Проверка state не пройдена. Запрос авторизации отклонён.")
    config = vk_id_client_config()
    client_id = client_id or config["client_id"]
    redirect_uri = redirect_uri or config["redirect_uri"]
    payload = _oauth_post(
        {
            "grant_type": "authorization_code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
            "device_id": device_id,
            "state": expected_state,
        },
        {"code": code},
        opener=opener,
    )
    response_state = str(payload.get("state") or "")
    if not response_state or not secrets.compare_digest(response_state, expected_state):
        raise VkAdapterError("VK ID вернул другой state. Токены не приняты.")
    if not payload.get("access_token") or not payload.get("refresh_token"):
        raise VkAdapterError("VK ID не выдал полный комплект токенов. Повторите авторизацию.")
    payload["device_id"] = device_id
    payload["client_id"] = client_id
    payload["redirect_uri"] = redirect_uri
    payload["expires_at"] = time.time() + max(0, int(payload.get("expires_in") or 0))
    return payload


def refresh_vk_id_tokens(
    *,
    refresh_token: str,
    device_id: str,
    client_id: str | None = None,
    redirect_uri: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Refresh tokens with rotation; caller must replace the old token pair."""
    if not refresh_token or not device_id:
        raise VkAdapterError("Сессия VK ID истекла. Подключите профиль заново.")
    config = vk_id_client_config()
    client_id = client_id or config["client_id"]
    redirect_uri = redirect_uri or config["redirect_uri"]
    state = secrets.token_urlsafe(32)
    payload = _oauth_post(
        {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "device_id": device_id,
            "state": state,
        },
        {"refresh_token": refresh_token},
        opener=opener,
    )
    response_state = str(payload.get("state") or "")
    if not response_state or not secrets.compare_digest(response_state, state):
        raise VkAdapterError("VK ID не подтвердил обновление сессии. Подключите профиль заново.")
    if not payload.get("access_token") or not payload.get("refresh_token"):
        raise VkAdapterError("VK ID не вернул обновлённую пару токенов. Подключите профиль заново.")
    payload["device_id"] = device_id
    payload["client_id"] = client_id
    payload["redirect_uri"] = redirect_uri
    payload["expires_at"] = time.time() + max(0, int(payload.get("expires_in") or 0))
    return payload


def vk_id_user_info(
    access_token: str,
    *,
    client_id: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Read the VK ID profile; the access token is never returned to the caller's UI."""
    if not access_token:
        raise VkAdapterError("Нет действующего токена VK ID. Подключите профиль.")
    client_id = client_id or vk_id_client_config()["client_id"]
    request = Request(
        f"{VK_ID_USER_INFO_URL}?{urlencode({'client_id': client_id})}",
        data=urlencode({"access_token": access_token}).encode("utf-8"),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        send = opener or urlopen
        with send(request, timeout=15) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        if exc.code in {401, 403}:
            detail = "VK ID не разрешил чтение профиля. Проверьте пользовательскую авторизацию."
        elif exc.code == 429:
            detail = "VK ID временно ограничил запросы профиля. Повторите позже."
        elif exc.code >= 500:
            detail = f"Сервис VK ID временно недоступен (HTTP {exc.code})."
        else:
            detail = f"VK ID вернул HTTP {exc.code} при чтении профиля."
        raise VkAdapterError(detail) from exc
    except (OSError, URLError, TimeoutError, ValueError) as exc:
        raise VkAdapterError("Не удалось получить профиль VK ID. Повторите проверку позже.") from exc
    if not isinstance(payload, dict) or payload.get("error"):
        raise VkAdapterError("VK ID не подтвердил данные профиля.")
    profile = payload.get("user") if isinstance(payload.get("user"), dict) else payload
    profile_id = profile.get("user_id") or profile.get("id") or payload.get("user_id")
    if profile_id is None:
        raise VkAdapterError("VK ID не вернул идентификатор профиля.")
    expected_user_id = _secret_value("SOCIAL_CONNECTOR_VK_EXPECTED_USER_ID") or "69001940"
    if str(profile_id) != expected_user_id:
        raise VkAdapterError(
            "Авторизован другой VK-профиль. Для AI MEDIA PRO ожидается Parfilov Tu "
            f"(ID {expected_user_id}). Токены этого профиля не сохранены в сессии."
        )
    first_name = str(profile.get("first_name") or "").strip()
    last_name = str(profile.get("last_name") or "").strip()
    return {
        "account_id": str(profile_id),
        "account_name": " ".join(part for part in (first_name, last_name) if part) or "Профиль VK",
        "screen_name": str(profile.get("screen_name") or ""),
        "can_publish": False,
    }
