"""OAuth 2.1 + PKCE client for Metricool MCP (local Streamlit Publisher)."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Mapping

RESOURCE = "https://ai.metricool.com/mcp"
OAUTH_METADATA = "https://ai.metricool.com/.well-known/oauth-authorization-server"
PROTECTED_RESOURCE_METADATA = "https://ai.metricool.com/.well-known/oauth-protected-resource"
DEFAULT_REDIRECT_URI = "https://ai-media-pro-integrated-publishing.streamlit.app/"
SCOPE = "mcp:read mcp:write"


class MetricoolOAuthError(RuntimeError):
    """Safe OAuth error suitable for display in the Publisher."""


def _secret(name: str) -> str:
    value = os.getenv(name, "").strip()
    if value:
        return value
    try:
        import streamlit as st
        return str(st.secrets.get(name, "")).strip()
    except Exception:
        return ""


def _request_json(url: str, *, method: str = "GET", payload: Mapping[str, Any] | None = None,
                  form: Mapping[str, Any] | None = None, headers: Mapping[str, str] | None = None) -> dict[str, Any]:
    data = None
    request_headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(dict(payload)).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    elif form is not None:
        data = urllib.parse.urlencode(dict(form)).encode("utf-8")
        request_headers["Content-Type"] = "application/x-www-form-urlencoded"
    if headers:
        request_headers.update(dict(headers))
    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # Never surface provider response bodies; they can contain sensitive details.
        raise MetricoolOAuthError(f"Metricool OAuth request failed (HTTP {exc.code}).") from None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        raise MetricoolOAuthError("Не удалось связаться с сервером авторизации Metricool.") from None
    if not isinstance(result, dict):
        raise MetricoolOAuthError("Metricool OAuth вернул неожиданный ответ.")
    return result


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _metadata() -> tuple[dict[str, Any], dict[str, Any]]:
    protected = _request_json(PROTECTED_RESOURCE_METADATA)
    authorization = _request_json(OAUTH_METADATA)
    servers = protected.get("authorization_servers") or []
    scopes = set(protected.get("scopes_supported") or [])
    if RESOURCE != protected.get("resource") or "https://ai.metricool.com" not in servers:
        raise MetricoolOAuthError("OAuth metadata Metricool не прошли проверку resource/issuer.")
    if not {"mcp:read", "mcp:write"}.issubset(scopes):
        raise MetricoolOAuthError("Metricool не объявил необходимые mcp:read и mcp:write scopes.")
    if authorization.get("issuer") != "https://ai.metricool.com":
        raise MetricoolOAuthError("Неожиданный OAuth issuer Metricool.")
    if "S256" not in (authorization.get("code_challenge_methods_supported") or []):
        raise MetricoolOAuthError("Metricool не подтвердил поддержку PKCE S256.")
    if "authorization_code" not in (authorization.get("grant_types_supported") or []):
        raise MetricoolOAuthError("Metricool не поддерживает authorization_code.")
    return protected, authorization


def begin_authorization(redirect_uri: str | None = None) -> tuple[str, dict[str, str]]:
    """Register a public local client and return its authorization URL + one-time PKCE state."""
    redirect = (redirect_uri or _secret("METRICOOL_OAUTH_REDIRECT_URI") or DEFAULT_REDIRECT_URI).strip()
    parsed = urllib.parse.urlparse(redirect)
    # Older builds registered the callback with a fixed query marker. Remove
    # only that known marker; OAuth providers append their own code/state query.
    if parsed.query:
        legacy_query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if legacy_query == [("oauth_provider", "metricool")]:
            redirect = parsed._replace(query="").geturl()
            parsed = urllib.parse.urlparse(redirect)
        else:
            raise MetricoolOAuthError(
                "Callback Metricool должен быть чистым URL без query-параметров."
            )
    if parsed.fragment:
        raise MetricoolOAuthError("Callback Metricool не должен содержать fragment.")
    protected, metadata = _metadata()
    registration_endpoint = metadata.get("registration_endpoint")
    if not registration_endpoint:
        raise MetricoolOAuthError("Metricool не объявил endpoint регистрации OAuth-клиента.")
    configured_redirect = bool(_secret("METRICOOL_OAUTH_REDIRECT_URI"))
    local_callback = parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1")
    hosted_callback = parsed.scheme == "https" and bool(parsed.hostname) and (
        configured_redirect or parsed.hostname == "ai-media-pro-integrated-publishing.streamlit.app"
    )
    if not (local_callback or hosted_callback):
        raise MetricoolOAuthError(
            "Callback Metricool должен быть localhost для локального запуска "
            "или HTTPS-адресом Publisher, явно заданным в METRICOOL_OAUTH_REDIRECT_URI."
        )
    if not str(registration_endpoint).startswith("https://app.metricool.com/"):
        raise MetricoolOAuthError("OAuth registration endpoint Metricool не прошёл проверку.")
    registration = _request_json(
        registration_endpoint,
        method="POST",
        payload={
            "client_name": "AI MEDIA PRO Publisher",
            "redirect_uris": [redirect],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )
    client_id = str(registration.get("client_id") or "").strip()
    if not client_id:
        raise MetricoolOAuthError("Metricool не выдал client_id при регистрации приложения.")
    verifier = secrets.token_urlsafe(64)
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    state = secrets.token_urlsafe(32)
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "scope": SCOPE,
        "resource": RESOURCE,
    }
    authorization_url = str(metadata.get("authorization_endpoint") or "")
    if not authorization_url.startswith("https://app.metricool.com/"):
        raise MetricoolOAuthError("OAuth authorization endpoint Metricool не прошёл проверку.")
    url = authorization_url + "?" + urllib.parse.urlencode(params)
    pending = {
        "client_id": client_id,
        "redirect_uri": redirect,
        "code_verifier": verifier,
        "state": state,
        "created_at": str(int(time.time())),
    }
    return url, pending


def finish_authorization(code: str, returned_state: str, pending: Mapping[str, Any]) -> dict[str, Any]:
    if not code or not returned_state or not secrets.compare_digest(
        returned_state, str(pending.get("state") or "")
    ):
        raise MetricoolOAuthError("Проверка state не пройдена. Запустите подключение Metricool заново.")
    try:
        created = int(pending.get("created_at") or 0)
    except (TypeError, ValueError):
        created = 0
    if not created or time.time() - created > 600:
        raise MetricoolOAuthError("Запрос авторизации Metricool истёк. Запустите подключение заново.")
    _, metadata = _metadata()
    token_endpoint = str(metadata.get("token_endpoint") or "")
    if not token_endpoint.startswith("https://app.metricool.com/"):
        raise MetricoolOAuthError("OAuth token endpoint Metricool не прошёл проверку.")
    tokens = _request_json(
        token_endpoint,
        method="POST",
        form={
            "grant_type": "authorization_code",
            "client_id": str(pending.get("client_id") or ""),
            "code": code,
            "redirect_uri": str(pending.get("redirect_uri") or ""),
            "code_verifier": str(pending.get("code_verifier") or ""),
            "resource": RESOURCE,
        },
    )
    if not tokens.get("access_token"):
        raise MetricoolOAuthError("Metricool не вернул access token.")
    tokens["obtained_at"] = int(time.time())
    tokens["client_id"] = str(pending.get("client_id") or "")
    tokens["redirect_uri"] = str(pending.get("redirect_uri") or "")
    return tokens


def refresh_tokens(tokens: Mapping[str, Any]) -> dict[str, Any]:
    refresh_token = str(tokens.get("refresh_token") or "")
    client_id = str(tokens.get("client_id") or "")
    if not refresh_token or not client_id:
        raise MetricoolOAuthError("Нет refresh token. Подключите Metricool заново.")
    _, metadata = _metadata()
    token_endpoint = str(metadata.get("token_endpoint") or "")
    if not token_endpoint.startswith("https://app.metricool.com/"):
        raise MetricoolOAuthError("OAuth token endpoint Metricool не прошёл проверку.")
    refreshed = _request_json(
        token_endpoint,
        method="POST",
        form={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": refresh_token,
            "resource": RESOURCE,
        },
    )
    if not refreshed.get("access_token"):
        raise MetricoolOAuthError("Metricool не обновил access token. Подключите аккаунт заново.")
    result = dict(tokens)
    result.update(refreshed)
    result["obtained_at"] = int(time.time())
    return result


def get_valid_access_token(tokens: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    current = dict(tokens)
    expires_in = int(current.get("expires_in") or 0)
    obtained_at = int(current.get("obtained_at") or 0)
    if expires_in and obtained_at and time.time() >= obtained_at + expires_in - 60:
        current = refresh_tokens(current)
    access = str(current.get("access_token") or "")
    if not access:
        raise MetricoolOAuthError("Metricool не авторизован. Подключите аккаунт.")
    return access, current


def _fernet():
    key = _secret("METRICOOL_TOKEN_ENCRYPTION_KEY")
    if not key:
        return None
    try:
        from cryptography.fernet import Fernet
        return Fernet(key.encode("ascii"))
    except Exception:
        raise MetricoolOAuthError("Ключ шифрования Metricool задан неверно.") from None


def save_tokens(tokens: Mapping[str, Any], path: str | Path | None = None) -> bool:
    """Persist tokens encrypted in Neon when configured, otherwise in the local encrypted file."""
    try:
        from publishing.store import get_database_provider
        if get_database_provider() == "neon_postgresql":
            from publishing.metricool_store import save_oauth_tokens
            return save_oauth_tokens(dict(tokens))
    except MetricoolOAuthError:
        raise
    except Exception as exc:
        # Persistence modules expose only safe, user-facing diagnostics. Preserve
        # those messages instead of hiding them behind a generic OAuth error.
        from publishing.metricool_store import MetricoolStoreError
        from publishing.store import DatabaseConnectionError
        if isinstance(exc, (MetricoolStoreError, DatabaseConnectionError)):
            raise MetricoolOAuthError(str(exc)) from None
        raise MetricoolOAuthError("Не удалось сохранить авторизацию Metricool в постоянном хранилище.") from None
    cipher = _fernet()
    if cipher is None:
        return False
    target = Path(path or os.getenv("METRICOOL_TOKEN_FILE", "data/metricool_oauth.enc"))
    target.parent.mkdir(parents=True, exist_ok=True)
    encrypted = cipher.encrypt(json.dumps(dict(tokens)).encode("utf-8"))
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_bytes(encrypted)
    try:
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    temporary.replace(target)
    return True


def load_tokens(path: str | Path | None = None) -> dict[str, Any] | None:
    try:
        from publishing.store import get_database_provider
        if get_database_provider() == "neon_postgresql":
            from publishing.metricool_store import load_oauth_tokens
            persisted = load_oauth_tokens()
            if persisted:
                return persisted
    except MetricoolOAuthError:
        raise
    except Exception as exc:
        # Keep safe storage diagnostics visible (invalid Fernet key, decryption
        # failure, or Neon connection failure) without exposing raw DB details.
        from publishing.metricool_store import MetricoolStoreError
        from publishing.store import DatabaseConnectionError
        if isinstance(exc, (MetricoolStoreError, DatabaseConnectionError)):
            raise MetricoolOAuthError(str(exc)) from None
        raise MetricoolOAuthError("Не удалось загрузить авторизацию Metricool из постоянного хранилища.") from None
    target = Path(path or os.getenv("METRICOOL_TOKEN_FILE", "data/metricool_oauth.enc"))
    if not target.is_file():
        return None
    cipher = _fernet()
    if cipher is None:
        return None
    try:
        decoded = json.loads(cipher.decrypt(target.read_bytes()).decode("utf-8"))
    except Exception:
        raise MetricoolOAuthError("Не удалось расшифровать сохранённую авторизацию Metricool.") from None
    if not isinstance(decoded, dict):
        return None
    try:
        from publishing.store import get_database_provider
        if get_database_provider() == "neon_postgresql":
            from publishing.metricool_store import save_oauth_tokens
            save_oauth_tokens(decoded)
    except Exception:
        raise MetricoolOAuthError(
            "Локальная авторизация Metricool прочитана, но её перенос в постоянное хранилище не удался."
        ) from None
    return decoded


def clear_tokens(path: str | Path | None = None) -> None:
    try:
        from publishing.store import get_database_provider
        if get_database_provider() == "neon_postgresql":
            from publishing.metricool_store import delete_oauth_tokens
            delete_oauth_tokens()
    except Exception:
        raise MetricoolOAuthError("Не удалось удалить сохранённую авторизацию Metricool.") from None
    target = Path(path or os.getenv("METRICOOL_TOKEN_FILE", "data/metricool_oauth.enc"))
    try:
        target.unlink(missing_ok=True)
    except OSError:
        raise MetricoolOAuthError("Не удалось удалить локальную копию токена Metricool.") from None


def process_streamlit_callback(st_module: Any | None = None) -> bool:
    """Process a Metricool callback using one-time PKCE state stored outside Streamlit."""
    if st_module is None:
        import streamlit as st_module

    query = st_module.query_params
    session_state = st_module.session_state
    token_key = "publishing_metricool_oauth_tokens"
    status_key = "publishing_metricool_oauth_status"
    notice_key = "publishing_metricool_oauth_notice"

    returned_state = str(query.get("state") or "")
    callback_code = str(query.get("code") or "")
    callback_error = str(query.get("error") or "")
    if not (callback_code or callback_error) or not returned_state:
        return False

    # Consume only a matching, unexpired state from Neon. Unknown OAuth callbacks
    # are left untouched so other providers (for example VK ID) can process them.
    try:
        from publishing.metricool_store import consume_oauth_pending
        pending = consume_oauth_pending(returned_state)
    except Exception:
        session_state[notice_key] = {
            "level": "error",
            "message": "Не удалось проверить сохранённый запрос OAuth Metricool. Проверьте подключение постоянного хранилища и начните авторизацию заново.",
        }
        return False
    if not isinstance(pending, dict):
        return False
    expected_state = str(pending.get("state") or "")
    if not expected_state or not secrets.compare_digest(returned_state, expected_state):
        return False

    session_state["main_navigation"] = "📣 Публикации и Рассылка"
    try:
        if callback_error:
            raise MetricoolOAuthError(
                "Вход в Metricool отменён или отклонён. Можно начать заново."
            )
        if not callback_code:
            raise MetricoolOAuthError(
                "Metricool не вернул код авторизации. Запустите подключение заново."
            )

        tokens = finish_authorization(callback_code, returned_state, pending)
        # A hosted OAuth callback must persist tokens before reporting success.
        # Session-only tokens disappear on the next Streamlit session restart.
        persisted = save_tokens(tokens)
        if not persisted:
            raise MetricoolOAuthError(
                "Metricool подтвердил авторизацию, но постоянное сохранение токена не выполнено. Проверьте Neon PostgreSQL и ключ шифрования."
            )
        session_state[token_key] = tokens
        session_state[status_key] = "saved"
        session_state[notice_key] = {
            "level": "success",
            "message": "Metricool успешно авторизован для Publisher. Токен сохранён в постоянном зашифрованном хранилище.",
        }
    except MetricoolOAuthError as exc:
        session_state.pop(token_key, None)
        session_state[notice_key] = {"level": "error", "message": str(exc)}
    finally:
        query.clear()
    return True
