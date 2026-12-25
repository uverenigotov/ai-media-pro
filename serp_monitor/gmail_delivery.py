"""Gmail SMTP delivery for Zmeelov notifications.

Credentials are read only from environment/secrets. Never hard-code app passwords.
"""
from __future__ import annotations

import json
import os
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any

DEFAULT_RECIPIENT = "pashor.mail@gmail.com"
DEFAULT_SMTP_HOST = "smtp.gmail.com"
DEFAULT_SMTP_PORT = 465


def _gmail_settings(env: Any) -> dict[str, Any]:
    getter = env.get
    sender = str(getter("ZMELOV_GMAIL_USER") or getter("GMAIL_USER") or "").strip()
    password = str(
        getter("ZMELOV_GMAIL_APP_PASSWORD")
        or getter("GMAIL_APP_PASSWORD")
        or ""
    ).replace(" ", "").strip()
    recipient = str(getter("ZMELOV_EMAIL_TO") or DEFAULT_RECIPIENT).strip()
    host = str(getter("ZMELOV_SMTP_HOST") or DEFAULT_SMTP_HOST).strip()
    try:
        port = int(getter("ZMELOV_SMTP_PORT") or DEFAULT_SMTP_PORT)
    except (TypeError, ValueError):
        port = DEFAULT_SMTP_PORT
    return {
        "sender": sender,
        "password": password,
        "recipient": recipient,
        "host": host,
        "port": port,
    }


def _event_context(payload_json: str) -> str:
    try:
        payload = json.loads(payload_json or "{}")
    except (TypeError, ValueError):
        payload = {}
    return " · ".join(
        value for value in (
            str(payload.get("search_engine") or "").upper(),
            str(payload.get("keyword") or ""),
            str(payload.get("region") or ""),
        ) if value
    )


def build_gmail_digest(
    sender: str,
    recipient: str,
    events: list[dict[str, Any]],
    extra_lines: list[str] | None = None,
) -> EmailMessage:
    """Build a plain-text digest without connecting to SMTP."""
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = "Змеелов — уведомления и отчёт мониторинга"
    lines = [
        "Змеелов — изменения в поисковой выдаче",
        f"Сформировано: {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        "",
    ]
    for event in events:
        context = _event_context(str(event.get("payload_json") or "{}"))
        suffix = f" ({context})" if context else ""
        lines.append(f"• {event.get('message', '')}{suffix}")
    if extra_lines:
        if events:
            lines.append("")
        lines.extend(str(line) for line in extra_lines)
    message.set_content("\n".join(lines).strip() + "\n")
    return message


def send_gmail_digest(
    db_path: str,
    *,
    env: Any = None,
    extra_lines: list[str] | None = None,
) -> dict[str, Any]:
    """Send pending notifications via Gmail SMTP SSL; mark sent only after success."""
    source = env if env is not None else os.environ
    settings = _gmail_settings(source)
    if not settings["sender"] or not settings["password"] or not settings["recipient"]:
        return {"status": "not_configured", "sent_events": 0}

    from .scheduler_alerts import ensure_notification_schema
    from publishing.store import connect

    ensure_notification_schema(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT event_id, message, payload_json, severity
            FROM zmeelov_serp_notifications
            WHERE delivery_status IN ('pending', 'error')
            ORDER BY created_at
            LIMIT 30
            """
        ).fetchall()
    events = [dict(row) for row in rows]
    if not events and not extra_lines:
        return {"status": "nothing_to_send", "sent_events": 0}

    message = build_gmail_digest(
        settings["sender"], settings["recipient"], events, extra_lines
    )
    event_ids = [str(event["event_id"]) for event in events]
    try:
        with smtplib.SMTP_SSL(
            settings["host"], settings["port"], timeout=20
        ) as smtp:
            smtp.login(settings["sender"], settings["password"])
            refused = smtp.send_message(message)
            if refused:
                raise smtplib.SMTPRecipientsRefused(refused)
    except (OSError, smtplib.SMTPException, ValueError) as exc:
        if event_ids:
            placeholders = ",".join("?" for _ in event_ids)
            with connect(db_path) as conn:
                conn.execute(
                    f"""
                    UPDATE zmeelov_serp_notifications
                    SET delivery_status='error', delivery_error=?
                    WHERE event_id IN ({placeholders})
                    """,
                    (type(exc).__name__, *event_ids),
                )
        return {
            "status": "error",
            "sent_events": 0,
            "error_type": type(exc).__name__,
        }

    if event_ids:
        placeholders = ",".join("?" for _ in event_ids)
        with connect(db_path) as conn:
            conn.execute(
                f"""
                UPDATE zmeelov_serp_notifications
                SET delivery_status='sent', delivered_at=?, delivery_error=''
                WHERE event_id IN ({placeholders})
                """,
                (datetime.now(timezone.utc).isoformat(timespec="seconds"), *event_ids),
            )
    return {
        "status": "sent",
        "sent_events": len(events),
        "messages": 1,
        "recipient": settings["recipient"],
    }



def _send_gmail_test_message(subject: str, body: str) -> dict[str, Any]:
    """Send a standalone Gmail SMTP test message without touching SERP jobs."""
    settings = _gmail_settings(os.environ)
    if not settings["sender"] or not settings["password"] or not settings["recipient"]:
        return {"status": "not_configured"}

    message = EmailMessage()
    message["From"] = settings["sender"]
    message["To"] = settings["recipient"]
    message["Subject"] = subject
    message.set_content(body)

    try:
        with smtplib.SMTP_SSL(
            settings["host"], settings["port"], timeout=20
        ) as smtp:
            smtp.login(settings["sender"], settings["password"])
            refused = smtp.send_message(message)
            if refused:
                raise smtplib.SMTPRecipientsRefused(refused)
    except (OSError, smtplib.SMTPException, ValueError) as exc:
        return {
            "status": "error",
            "stage": "send",
            "error_type": type(exc).__name__,
        }
    return {"status": "sent", "recipient": settings["recipient"]}


def send_gmail_test_email() -> dict[str, Any]:
    """Send the explicit Zmeelov Gmail delivery test; does not run SERP."""
    sent_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    body = (
        "Тестовое письмо от AI MEDIA PRO — Змеелов.\\n\\n"
        "Gmail SMTP авторизация и отправка письма проверены.\\n"
        "Это тестовое сообщение. SERP-опросчик не запускался.\\n"
        f"Время отправки: {sent_at}\\n"
    )
    return _send_gmail_test_message("Змеелов — тест доставки Gmail", body)


def send_gmail_test() -> dict[str, Any]:
    """Backward-compatible Gmail test action used by the worker entry point."""
    return _send_gmail_test_message(
        "AI MEDIA PRO — тест Gmail",
        "Тестовое письмо от Змеелова.\\nПроверка отправки Gmail прошла успешно.",
    )
