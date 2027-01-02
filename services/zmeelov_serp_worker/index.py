"""Yandex Cloud Function entry point for the Zmeelov timer worker.

HTTP requests from Streamlit use one shared application key:
ZMELOV_YC_INVOKE_API_KEY, sent as Authorization: Api-Key <value>.

Timer invocations are direct Yandex Cloud events and do not use HTTP headers;
their access is controlled by Yandex Cloud IAM.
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


def _get_header(headers: Any, name: str) -> str:
    if not isinstance(headers, dict):
        return ""
    target = name.lower()
    for key, value in headers.items():
        if str(key).lower() == target:
            return str(value or "").strip()
    return ""


def _decode_http_event(event: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    """Decode an HTTP-trigger wrapper while retaining its headers for auth."""
    if "body" not in event or "action" in event:
        return event, False

    body = event.get("body") or ""
    try:
        if event.get("isBase64Encoded"):
            body = base64.b64decode(body).decode("utf-8")
        payload = json.loads(body)
    except (TypeError, ValueError, UnicodeDecodeError):
        return None, True

    if not isinstance(payload, dict):
        return None, True
    return payload, True


def _authorize_http_request(event: dict[str, Any]) -> tuple[bool, dict[str, Any] | None]:
    """Use one shared key for every HTTP action; never expose its value."""
    expected = str(os.environ.get("ZMELOV_YC_INVOKE_API_KEY") or "").strip()
    if not expected:
        return False, _json_response(
            {"status": "error", "reason": "authorization_not_configured"}, 503
        )

    supplied = _get_header(event.get("headers"), "Authorization")
    prefix = "Api-Key "
    if not supplied.startswith(prefix):
        return False, _json_response(
            {"status": "error", "reason": "unauthorized"}, 401
        )

    provided = supplied[len(prefix):].strip()
    if not provided or not hmac.compare_digest(provided, expected):
        return False, _json_response(
            {"status": "error", "reason": "unauthorized"}, 401
        )
    return True, None


def _handle_news_action(event: dict[str, Any]) -> dict[str, Any]:
    from serp_monitor import news_management

    token = str(os.environ.get("ZMELOV_NEWS_GITHUB_TOKEN") or "").strip()
    if not token:
        return {"status": "error", "reason": "missing_github_token"}

    action = str(event.get("action") or "")
    slug = str(event.get("slug") or "")
    try:
        if action == "news_list":
            return news_management.list_news(token)
        if action == "news_read":
            return news_management.read_news(token, slug)
        if action == "news_save":
            return news_management.save_news(
                token, slug, str(event.get("html") or ""),
                str(event.get("title") or ""),
                str(event.get("seo_title") or ""),
                str(event.get("excerpt") or ""),
            )
        if action == "news_delete":
            return news_management.delete_news(token, slug)
        if action == "news_create":
            article = event.get("article") if isinstance(event.get("article"), dict) else {}
            return news_management.create_news(
                token,
                {
                    **article,
                    "image_url": event.get("image_url") or "",
                    "inline_image_urls": event.get("inline_image_urls") or [],
                },
            )
        if action == "news_upload_image":
            return news_management.upload_news_image(
                token, slug, str(event.get("filename") or ""),
                str(event.get("data_base64") or ""),
            )
        return {"status": "error", "reason": "unknown_news_action"}
    except ValueError as exc:
        return {"status": "invalid_request", "reason": str(exc)}
    except Exception as exc:
        return {"status": "error", "reason": type(exc).__name__}


def handler(event, context):
    raw_mode = isinstance(event, (str, bytes, bytearray))

    if raw_mode:
        try:
            if isinstance(event, (bytes, bytearray)):
                event = bytes(event).decode("utf-8")
            event = json.loads(event)
        except (TypeError, ValueError, UnicodeDecodeError):
            return json.dumps(
                {"status": "error", "reason": "invalid_json"},
                ensure_ascii=False,
            )

    is_http = False
    if isinstance(event, dict):
        payload, is_http = _decode_http_event(event)
        if payload is None:
            return _json_response(
                {"status": "error", "reason": "invalid_json"}, 400
            )
        if is_http:
            authorized, error_response = _authorize_http_request(event)
            if not authorized:
                return error_response
        event = payload

    if isinstance(event, dict) and str(event.get("action") or "").startswith("news_"):
        result = _handle_news_action(event)
        if raw_mode:
            return json.dumps(result, ensure_ascii=False, default=str)
        status = str(result.get("status") or "error")
        status_code = 200 if status in {
            "ok", "saved", "deleted", "created", "uploaded"
        } else (
            409 if status in {"conflict", "verification_pending"} else (
                400 if status == "invalid_request" else 500
            )
        )
        return _json_response(result, status_code)

    if isinstance(event, dict) and event.get("action") in {
        "gmail_send_test", "gmail_test"
    }:
        from serp_monitor.gmail_delivery import (
            send_gmail_test,
            send_gmail_test_email,
        )
        result = (
            send_gmail_test_email()
            if event.get("action") == "gmail_send_test"
            else send_gmail_test()
        )
        if raw_mode:
            return json.dumps(result, ensure_ascii=False, default=str)
        return _json_response(result, 200 if result.get("status") == "sent" else 500)

    if raw_mode:
        return json.dumps(
            {"status": "error", "reason": "unknown_action"},
            ensure_ascii=False,
        )

    # Direct timer events are authenticated by Yandex Cloud IAM, not HTTP headers.
    return scheduler_handler(event, context)


__all__ = ["handler"]
