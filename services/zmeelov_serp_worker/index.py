"""Yandex Cloud Function entry point for the Zmeelov timer worker.

Scheduled direct invocations run SERP monitoring under Yandex Cloud IAM.
HTTP requests from Streamlit require the shared invoke key. Manual news
management additionally requires its separate manual-operation key.
Publishing is not part of the scheduled worker.
"""
from __future__ import annotations

import base64
import hmac
import json
import os
from typing import Any

from serp_monitor.scheduler import handler as scheduler_handler


def _json_response(result: dict[str, Any], status_code: int = 200) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json; charset=utf-8"},
        "body": json.dumps(result, ensure_ascii=False, default=str),
    }


def _header(event: dict[str, Any], name: str) -> str:
    """Read a header case-insensitively from common HTTP gateway event shapes."""
    target = name.lower()
    for container_name in ("headers", "multiValueHeaders"):
        headers = event.get(container_name)
        if not isinstance(headers, dict):
            continue
        for key, value in headers.items():
            if str(key).lower() == target:
                if isinstance(value, (list, tuple)):
                    value = value[0] if value else ""
                return str(value or "").strip()
    return ""


def _normalize_key_header(value: Any) -> str:
    """Accept a raw secret or the canonical 'Api-Key <secret>' form."""
    supplied = str(value or "").strip()
    parts = supplied.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "api-key":
        return parts[1].strip()
    return supplied


def _provided_key(event: dict[str, Any], header_name: str) -> str:
    return _normalize_key_header(_header(event, header_name))


def _secret_matches(provided: str, secret_name: str) -> bool:
    expected = str(os.environ.get(secret_name) or "").strip()
    return bool(expected and provided and hmac.compare_digest(provided, expected))


def _decode_http_event(event: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    """Decode HTTP wrappers with either a JSON-string or object body."""
    if "body" not in event:
        return event, False
    body = event.get("body")
    try:
        if event.get("isBase64Encoded"):
            if not isinstance(body, (str, bytes, bytearray)):
                return None, True
            body = base64.b64decode(body).decode("utf-8")
        payload = body if isinstance(body, dict) else json.loads(body or "")
    except (TypeError, ValueError, UnicodeDecodeError):
        return None, True
    if not isinstance(payload, dict):
        return None, True
    return payload, True


def _authorize_http_request(event: dict[str, Any]) -> dict[str, Any] | None:
    """Return an HTTP error response, or None when the shared key is valid."""
    expected = str(os.environ.get("ZMELOV_YC_INVOKE_API_KEY") or "").strip()
    if not expected:
        return _json_response(
            {"status": "error", "reason": "authorization_not_configured"}, 503
        )
    supplied = _provided_key(event, "Authorization")
    if not supplied:
        return _json_response(
            {"status": "error", "reason": "authorization_header_missing"}, 401
        )
    if not hmac.compare_digest(supplied, expected):
        return _json_response(
            {"status": "error", "reason": "unauthorized"}, 401
        )
    return None


def _authorize_news_action(event: dict[str, Any]) -> dict[str, Any] | None:
    """Protect manual news endpoints with the second existing key."""
    invoke_key = _provided_key(event, "Authorization")
    if not _secret_matches(invoke_key, "ZMELOV_YC_INVOKE_API_KEY"):
        return _json_response({"status": "error", "reason": "unauthorized"}, 401)
    manual_key = _normalize_key_header(_header(event, "X-Zmeelov-Manual-Key"))
    if not _secret_matches(manual_key, "ZMELOV_MANUAL_PUBLISH_KEY"):
        return _json_response(
            {"status": "error", "reason": "manual_authorization_required"}, 403
        )
    return None


def _health_payload() -> dict[str, Any]:
    """Expose presence-only diagnostics; never return secret values or lengths."""
    return {
        "status": "ok",
        "worker": "zmeelov-serp-worker",
        "publishing_enabled": False,
        "checks": {
            "database_url": bool(str(os.environ.get("DATABASE_URL") or "").strip()),
            "xmlstock_user_id": bool(str(os.environ.get("XMLSTOCK_USER_ID") or "").strip()),
            "xmlstock_api_key": bool(str(os.environ.get("XMLSTOCK_API_KEY") or "").strip()),
            "gmail_user": bool(str(os.environ.get("ZMELOV_GMAIL_USER") or os.environ.get("GMAIL_USER") or "").strip()),
            "gmail_app_password": bool(str(os.environ.get("ZMELOV_GMAIL_APP_PASSWORD") or os.environ.get("GMAIL_APP_PASSWORD") or "").strip()),
            "telegram_bot_token": bool(str(os.environ.get("ZMELOV_TELEGRAM_BOT_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()),
            "telegram_chat_id": bool(str(os.environ.get("ZMELOV_TELEGRAM_CHAT_ID") or os.environ.get("TELEGRAM_CHAT_ID") or "").strip()),
            "yandex_oauth_token": any(bool(str(os.environ.get(key) or "").strip()) for key in (
                "ZMELOV_YANDEX_OAUTH_TOKEN", "YANDEX_OAUTH_TOKEN",
                "YANDEX_OAUTH_ACCESS_TOKEN", "YANDEX_TOKEN",
            )),
            "invoke_api_key_configured": bool(str(os.environ.get("ZMELOV_YC_INVOKE_API_KEY") or "").strip()),
            "manual_publish_key_configured": bool(str(os.environ.get("ZMELOV_MANUAL_PUBLISH_KEY") or "").strip()),
            "news_github_token_configured": bool(str(os.environ.get("ZMELOV_NEWS_GITHUB_TOKEN") or "").strip()),
        },
    }


def _handle_news_action(payload: dict[str, Any]) -> dict[str, Any]:
    from serp_monitor import news_management

    token = str(os.environ.get("ZMELOV_NEWS_GITHUB_TOKEN") or "").strip()
    if not token:
        return {"status": "error", "reason": "missing_github_token"}
    action = str(payload.get("action") or "")
    slug = str(payload.get("slug") or "")
    try:
        if action == "news_list":
            return news_management.list_news(token)
        if action == "news_read":
            return news_management.read_news(token, slug)
        if action == "news_save":
            return news_management.save_news(
                token, slug, str(payload.get("html") or ""),
                str(payload.get("title") or ""),
                str(payload.get("seo_title") or ""),
                str(payload.get("excerpt") or ""),
            )
        if action == "news_delete":
            return news_management.delete_news(token, slug)
        if action == "news_create":
            article = payload.get("article") if isinstance(payload.get("article"), dict) else {}
            return news_management.create_news(
                token, {**article,
                    "image_url": payload.get("image_url") or "",
                    "inline_image_urls": payload.get("inline_image_urls") or []},
            )
        if action == "news_upload_image":
            return news_management.upload_news_image(
                token, slug, str(payload.get("filename") or ""),
                str(payload.get("data_base64") or ""),
            )
        return {"status": "error", "reason": "unknown_news_action"}
    except ValueError as exc:
        return {"status": "invalid_request", "reason": str(exc)}
    except Exception as exc:
        return {"status": "error", "reason": type(exc).__name__}


def handler(event: Any, context: Any = None):
    raw_mode = isinstance(event, (str, bytes, bytearray))
    if raw_mode:
        try:
            if isinstance(event, (bytes, bytearray)):
                event = bytes(event).decode("utf-8")
            event = json.loads(event)
        except (TypeError, ValueError, UnicodeDecodeError):
            return json.dumps({"status": "error", "reason": "invalid_json"}, ensure_ascii=False)

    request_event = event if isinstance(event, dict) else {}
    if isinstance(event, dict):
        payload, is_http = _decode_http_event(event)
        if payload is None:
            return _json_response({"status": "error", "reason": "invalid_json"}, 400)
        if is_http:
            auth_error = _authorize_http_request(event)
            if auth_error is not None:
                return auth_error
        event = payload

    if isinstance(event, dict) and str(event.get("action") or "").startswith("news_"):
        news_auth_error = _authorize_news_action(request_event)
        if news_auth_error is not None:
            return news_auth_error
        result = _handle_news_action(event)
        if raw_mode:
            return json.dumps(result, ensure_ascii=False, default=str)
        status = str(result.get("status") or "error")
        status_code = 200 if status in {"ok", "saved", "deleted", "created", "uploaded"} else (
            409 if status in {"conflict", "verification_pending"} else (
                400 if status == "invalid_request" else 500
            )
        )
        return _json_response(result, status_code)

    if isinstance(event, dict) and event.get("action") in {"gmail_send_test", "gmail_test"}:
        from serp_monitor.gmail_delivery import send_gmail_test, send_gmail_test_email
        result = send_gmail_test_email() if event.get("action") == "gmail_send_test" else send_gmail_test()
        if raw_mode:
            return json.dumps(result, ensure_ascii=False, default=str)
        return _json_response(result, 200 if result.get("status") == "sent" else 500)

    if isinstance(event, dict) and event.get("action") == "health":
        result = _health_payload()
        if raw_mode:
            return json.dumps(result, ensure_ascii=False, default=str)
        return _json_response(result, 200)

    if isinstance(event, dict) and event.get("action"):
        if raw_mode:
            return json.dumps({"status": "error", "reason": "unknown_action"}, ensure_ascii=False)
        return _json_response({"status": "error", "reason": "unknown_action"}, 400)

    # Direct timer events are authenticated by Yandex Cloud IAM, not HTTP headers.
    return scheduler_handler(event, context)


__all__ = ["handler"]
