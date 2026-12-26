"""Yandex Cloud Function entry point for the Zmeelov timer worker."""

import base64
import hmac
import json
import os

from serp_monitor.scheduler import handler as scheduler_handler


def handler(event, context):
    raw_mode = isinstance(event, (str, bytes, bytearray))

    if raw_mode:
        try:
            event = json.loads(event)
        except (TypeError, ValueError, UnicodeDecodeError):
            return json.dumps(
                {"status": "error", "reason": "invalid_json"},
                ensure_ascii=False,
            )
    elif isinstance(event, dict) and "body" in event and "action" not in event:
        # Yandex Cloud HTTP triggers wrap the caller's JSON in event["body"].
        body = event.get("body") or ""
        try:
            if event.get("isBase64Encoded"):
                body = base64.b64decode(body).decode("utf-8")
            event = json.loads(body)
        except (TypeError, ValueError, UnicodeDecodeError):
            return {
                "statusCode": 400,
                "headers": {"Content-Type": "application/json; charset=utf-8"},
                "body": json.dumps({"status": "error", "reason": "invalid_json"}, ensure_ascii=False),
            }

    if isinstance(event, dict) and event.get("action") == "gmail_send_test":
        from serp_monitor.gmail_delivery import send_gmail_test_email

        result = send_gmail_test_email()

        if raw_mode:
            return json.dumps(result, ensure_ascii=False)

        return {
            "statusCode": 200 if result.get("status") == "sent" else 500,
            "headers": {
                "Content-Type": "application/json; charset=utf-8"
            },
            "body": json.dumps(result, ensure_ascii=False),
        }

    if isinstance(event, dict) and event.get("action") == "gmail_test":
        from serp_monitor.gmail_delivery import send_gmail_test

        result = send_gmail_test()

        if raw_mode:
            return json.dumps(result, ensure_ascii=False)

        return {
            "statusCode": 200 if result.get("status") == "sent" else 500,
            "headers": {
                "Content-Type": "application/json; charset=utf-8"
            },
            "body": json.dumps(result, ensure_ascii=False),
        }

    if isinstance(event, dict) and event.get("action") == "news_publish_now":
        expected_key = str(os.environ.get("ZMELOV_MANUAL_PUBLISH_KEY") or "").strip()
        supplied_key = str(event.get("manual_key") or "").strip()
        authorized = bool(expected_key and supplied_key and hmac.compare_digest(
            supplied_key, expected_key
        ))
        if authorized:
            from serp_monitor.seo_editorial import maybe_publish_due_article
            result = maybe_publish_due_article(
                os.environ,
                force=True,
                expected_slug=str(event.get("expected_slug") or "").strip() or None,
            )
        else:
            result = {"status": "unauthorized", "reason": "manual_publish_not_authorized"}

        if raw_mode:
            return json.dumps(result, ensure_ascii=False)

        status_code = 200 if result.get("status") in {"published", "verification_pending"} else (
            401 if result.get("status") == "unauthorized" else 409
        )
        return {
            "statusCode": status_code,
            "headers": {"Content-Type": "application/json; charset=utf-8"},
            "body": json.dumps(result, ensure_ascii=False),
        }

    if raw_mode:
        return json.dumps(
            {"status": "error", "reason": "unknown_action"},
            ensure_ascii=False,
        )

    return scheduler_handler(event, context)


__all__ = ["handler"]
