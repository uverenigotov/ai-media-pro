"""Yandex Cloud Function entry point for the Zmeelov timer worker."""

import base64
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


    if isinstance(event, dict) and str(event.get("action") or "").startswith("news_"):
        from serp_monitor import news_management

        token = str(os.environ.get("ZMELOV_NEWS_GITHUB_TOKEN") or "").strip()
        if not token:
            result = {"status": "error", "reason": "missing_github_token"}
        else:
            action = str(event.get("action") or "")
            slug = str(event.get("slug") or "")
            try:
                if action == "news_list":
                    result = news_management.list_news(token)
                elif action == "news_read":
                    result = news_management.read_news(token, slug)
                elif action == "news_save":
                    result = news_management.save_news(
                        token, slug, str(event.get("html") or ""),
                        str(event.get("title") or ""),
                        str(event.get("seo_title") or ""),
                        str(event.get("excerpt") or ""),
                    )
                elif action == "news_delete":
                    result = news_management.delete_news(token, slug)
                elif action == "news_create":
                    article = event.get("article") if isinstance(event.get("article"), dict) else {}
                    result = news_management.create_news(
                        token, {**article, "image_url": event.get("image_url") or "",
                                "inline_image_urls": event.get("inline_image_urls") or []}
                    )
                elif action == "news_upload_image":
                    result = news_management.upload_news_image(
                        token, slug, str(event.get("filename") or ""),
                        str(event.get("data_base64") or ""),
                    )
                else:
                    result = {"status": "error", "reason": "unknown_news_action"}
            except ValueError as exc:
                result = {"status": "invalid_request", "reason": str(exc)}
            except Exception as exc:
                result = {"status": "error", "reason": type(exc).__name__}

        if raw_mode:
            return json.dumps(result, ensure_ascii=False)
        status = str(result.get("status") or "error")
        status_code = 200 if status in {"ok", "saved", "deleted", "created", "uploaded"} else (
            409 if status in {"conflict", "verification_pending"} else (
                400 if status == "invalid_request" else 500
            )
        )
        return {
            "statusCode": status_code,
            "headers": {"Content-Type": "application/json; charset=utf-8"},
            "body": json.dumps(result, ensure_ascii=False),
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

    if raw_mode:
        return json.dumps(
            {"status": "error", "reason": "unknown_action"},
            ensure_ascii=False,
        )

    return scheduler_handler(event, context)


__all__ = ["handler"]
