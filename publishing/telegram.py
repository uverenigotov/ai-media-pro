"""Explicit Telegram Bot API adapter for Publishing.

This module is never invoked by the Streamlit UI. Call publish_job only from an
explicitly enabled delivery worker after the user configures a dedicated
Publishing bot and destination. It does not read the repair bot credentials.
"""
from __future__ import annotations

import json
import mimetypes
import os
import uuid
from pathlib import Path
from typing import Any, Callable

from publishing.store import ensure_publishing_hashtags
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class TelegramAdapterError(RuntimeError):
    """Safe, user-displayable Telegram delivery error."""


def _secret_value(name: str) -> str:
    """Read a dedicated secret from the process environment or Streamlit Secrets."""
    value = os.getenv(name, "").strip()
    if value:
        return value
    try:
        import streamlit as st
        return str(st.secrets.get(name, "")).strip()
    except Exception:
        return ""


def is_telegram_configured() -> bool:
    """Return whether dedicated Publishing credentials are present."""
    return bool(
        _secret_value("PUBLISHING_TELEGRAM_BOT_TOKEN")
        and _secret_value("PUBLISHING_TELEGRAM_CHAT_ID")
    )


def _multipart(fields: dict[str, str], file_field: str, filename: str,
               mime_type: str, file_bytes: bytes) -> tuple[bytes, str]:
    boundary = "----AIMediaPro" + uuid.uuid4().hex
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.extend([
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
            value.encode("utf-8"),
            b"\r\n",
        ])
    safe_filename = Path(filename).name.replace('"', "_")
    chunks.extend([
        f"--{boundary}\r\n".encode(),
        (f'Content-Disposition: form-data; name="{file_field}"; '
         f'filename="{safe_filename}"\r\n').encode(),
        f"Content-Type: {mime_type}\r\n\r\n".encode(),
        file_bytes,
        b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ])
    return b"".join(chunks), boundary


def _api_get(method: str, token: str, params: dict[str, Any],
             opener: Callable[..., Any] | None = None) -> dict[str, Any]:
    query = urlencode(params)
    request = Request(
        f"https://api.telegram.org/bot{token}/{method}?{query}",
        method="GET",
    )
    try:
        with (opener or urlopen)(request, timeout=15) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, URLError, TimeoutError, ValueError) as exc:
        raise TelegramAdapterError(
            "Не удалось проверить Telegram API. Проверьте соединение и настройки."
        ) from exc
    if not isinstance(payload, dict) or not payload.get("ok"):
        error_code = payload.get("error_code") if isinstance(payload, dict) else None
        if error_code == 401:
            message = "Telegram отклонил токен Publishing-бота."
        elif error_code == 403:
            message = "Бот не имеет доступа к выбранному каналу или чату."
        else:
            message = "Telegram не подтвердил проверку подключения. Проверьте chat ID и права бота."
        raise TelegramAdapterError(message)
    result = payload.get("result")
    if not isinstance(result, dict):
        raise TelegramAdapterError("Telegram вернул некорректный ответ при проверке подключения.")
    return result


def verify_telegram_connection(
    *,
    token: str | None = None,
    chat_id: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Read-only check of bot identity, destination and posting permissions."""
    bot_token = (token or _secret_value("PUBLISHING_TELEGRAM_BOT_TOKEN")).strip()
    destination = (chat_id or _secret_value("PUBLISHING_TELEGRAM_CHAT_ID")).strip()
    if not bot_token or not destination:
        raise TelegramAdapterError(
            "Telegram Publishing не настроен: нужны отдельные реквизиты Publishing."
        )

    bot = _api_get("getMe", bot_token, {}, opener)
    chat = _api_get("getChat", bot_token, {"chat_id": destination}, opener)
    member = _api_get(
        "getChatMember",
        bot_token,
        {"chat_id": destination, "user_id": bot.get("id")},
        opener,
    )
    status = member.get("status")
    if chat.get("type") == "channel":
        allowed = status == "administrator" and member.get("can_post_messages") is True
    else:
        allowed = status in {"administrator", "creator"} or (
            status == "member" and member.get("can_send_messages") is True
        )
    if not allowed:
        raise TelegramAdapterError(
            "Бот найден, но не имеет подтверждённого права публикации в выбранном канале/чате."
        )
    return {
        "bot_username": bot.get("username") or "",
        "chat_title": chat.get("title") or chat.get("username") or destination,
        "chat_type": chat.get("type") or "",
        "can_publish": True,
    }


def publish_job(
    job: dict[str, Any],
    media_path: str | Path | None = None,
    *,
    token: str | None = None,
    chat_id: str | None = None,
    timeout: int = 20,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Publish one Telegram job. Network delivery happens only on explicit call."""
    bot_token = (token or _secret_value("PUBLISHING_TELEGRAM_BOT_TOKEN")).strip()
    destination = (chat_id or _secret_value("PUBLISHING_TELEGRAM_CHAT_ID")).strip()
    if not bot_token or not destination:
        raise TelegramAdapterError(
            "Telegram Publishing не настроен: нужны отдельные PUBLISHING_TELEGRAM_BOT_TOKEN и PUBLISHING_TELEGRAM_CHAT_ID."
        )

    title = str(job.get("title") or "").strip()
    caption = ensure_publishing_hashtags(str(job.get("caption") or ""))
    text = "\n\n".join(part for part in (title, caption) if part)
    if not text:
        text = " "
    if media_path:
        path = Path(media_path)
        if not path.is_file():
            raise TelegramAdapterError("Файл публикации не найден в приватном хранилище.")
        extension = path.suffix.lower()
        if extension in {".jpg", ".jpeg", ".png"}:
            method, file_field = "sendPhoto", "photo"
            mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            max_file_bytes = 10 * 1024 * 1024
        elif extension == ".mp4":
            method, file_field = "sendVideo", "video"
            mime_type = "video/mp4"
            max_file_bytes = 50 * 1024 * 1024
        elif extension == ".gif":
            method, file_field = "sendAnimation", "animation"
            mime_type = "image/gif"
            max_file_bytes = 50 * 1024 * 1024
        elif extension in {".webp", ".mov", ".avi"}:
            method, file_field = "sendDocument", "document"
            mime_type = (
                "video/x-msvideo" if extension == ".avi"
                else mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            )
            max_file_bytes = 50 * 1024 * 1024
        else:
            raise TelegramAdapterError("Telegram Publishing поддерживает JPG, PNG, WEBP, GIF, MP4, MOV и AVI.")
        if path.stat().st_size > max_file_bytes:
            raise TelegramAdapterError(
                f"Файл превышает лимит Telegram для выбранного типа отправки ({max_file_bytes // (1024 * 1024)} МБ)."
            )
        if len(text) > 1024:
            raise TelegramAdapterError("Текст с медиа превышает лимит подписи Telegram (1024 символа).")
        body, boundary = _multipart(
            {"chat_id": destination, "caption": text},
            file_field, path.name, mime_type, path.read_bytes(),
        )
        content_type = f"multipart/form-data; boundary={boundary}"
    else:
        if len(text) > 4096:
            raise TelegramAdapterError("Текст превышает лимит Telegram (4096 символов).")
        method = "sendMessage"
        body = json.dumps(
            {"chat_id": destination, "text": text},
            ensure_ascii=False,
        ).encode("utf-8")
        content_type = "application/json"

    request = Request(
        f"https://api.telegram.org/bot{bot_token}/{method}",
        data=body,
        headers={"Content-Type": content_type},
        method="POST",
    )
    send = opener or urlopen
    try:
        with send(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, URLError, TimeoutError, ValueError) as exc:
        raise TelegramAdapterError(
            "Не удалось получить подтверждение от Telegram. Проверьте соединение и журнал доставки."
        ) from exc

    if not isinstance(payload, dict) or not payload.get("ok"):
        error_code = payload.get("error_code") if isinstance(payload, dict) else None
        if error_code == 401:
            message = "Telegram отклонил авторизацию бота. Проверьте Publishing-токен."
        elif error_code == 403:
            message = "У бота нет доступа к выбранному чату или каналу."
        elif error_code == 400:
            message = "Telegram отклонил параметры публикации. Проверьте чат и формат содержимого."
        else:
            message = "Telegram не подтвердил публикацию. Проверьте настройки и журнал доставки."
        raise TelegramAdapterError(message)

    result = payload.get("result") or {}
    return {
        "message_id": result.get("message_id"),
        "chat_id": (result.get("chat") or {}).get("id"),
        "platform": "telegram",
    }
