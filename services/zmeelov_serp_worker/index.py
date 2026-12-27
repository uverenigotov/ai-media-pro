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
            article_payload = event.get("article")
            if article_payload is not None and not isinstance(article_payload, dict):
                result = {"status": "invalid_request", "reason": "article_must_be_an_object"}
            else:
                encoded_images = event.get("images_base64") or []
                try:
                    if not isinstance(encoded_images, list) or len(encoded_images) > 3:
                        raise ValueError("invalid_image_list")
                    if sum(len(str(item.get("content") or "")) for item in encoded_images if isinstance(item, dict)) > 1_333_336:
                        raise ValueError("image_payload_too_large")
                    image_assets = []
                    for item in encoded_images:
                        if not isinstance(item, dict):
                            raise ValueError("invalid_image_item")
                        encoded = str(item.get("content") or "")
                        raw = base64.b64decode(encoded, validate=True)
                        image_assets.append({
                            "bytes": raw,
                            "extension": str(item.get("extension") or "").lower(),
                        })
                except (ValueError, TypeError):
                    image_assets = None
                    result = {"status": "invalid_image", "reason": "invalid_base64_payload"}
                else:
                    try:
                        result = maybe_publish_due_article(
                            os.environ,
                            force=True,
                            expected_slug=str(event.get("expected_slug") or "").strip() or None,
                            article_payload=article_payload,
                            image_assets=image_assets,
                        )
                    except ValueError as exc:
                        result = {"status": "invalid_article", "reason": str(exc)}

        else:
            result = {"status": "unauthorized", "reason": "manual_publish_not_authorized"}

        if raw_mode:
            return json.dumps(result, ensure_ascii=False)

        status_code = 200 if result.get("status") == "published" else (
            202 if result.get("status") == "verification_pending" else (
                401 if result.get("status") == "unauthorized" else (
                    400 if result.get("status") in {"invalid_request", "invalid_article", "invalid_image"} else 409
                )
            )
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
