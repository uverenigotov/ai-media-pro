"""Yandex Cloud Function entry point for the Zmeelov timer worker."""

import json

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

    if raw_mode:
        return json.dumps(
            {"status": "error", "reason": "unknown_action"},
            ensure_ascii=False,
        )

    return scheduler_handler(event, context)


__all__ = ["handler"]
