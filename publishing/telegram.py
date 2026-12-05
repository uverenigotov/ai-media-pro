"""Telegram Bot API adapter for AI MEDIA PRO publication jobs.

This module is deliberately not wired into the worker or UI. Calling
publish_telegram performs a real Telegram send; callers must opt in explicitly.
Credentials are supplied at runtime and are never stored in SQLite.
"""
from __future__ import annotations

import json
import mimetypes
import os
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from publishing.media_store import resolve_media_path
from publishing.store import connect

API_ROOT = "https://api.telegram.org"
TIMEOUT_SECONDS = 60
MAX_TEXT_LENGTH = 4096
MAX_CAPTION_LENGTH = 1024


class TelegramPublishError(RuntimeError):
    """Safe, user-facing Telegram delivery error."""


def _multipart(fields: dict[str, str], file_field: str, filename: str,
               content_type: str, payload: bytes) -> tuple[bytes, str]:
    boundary = "----AIMediaPro" + uuid.uuid4().hex
    chunks: list[bytes] = []
    for key, value in fields.items():
        chunks.extend([
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode(),
            value.encode("utf-8"),
            b"\r\n",
        ])
    safe_name = Path(filename).name.replace('"', "")
    chunks.extend([
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="{file_field}"; filename="{safe_name}"\r\n'.encode(),
        f"Content-Type: {content_type}\r\n\r\n".encode(),
        payload,
        b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ])
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _api_call(token: str, method: str, fields: dict[str, str],
              file_info: tuple[str, str, bytes] | None = None,
              opener: Callable[..., Any] = urlopen) -> dict[str, Any]:
    if file_info is None:
        body = json.dumps(fields, ensure_ascii=False).encode("utf-8")
        content_type = "application/json"
    else:
        filename, mime_type, payload = file_info
        body, content_type = _multipart(fields, "photo" if method == "sendPhoto" else "video",
                                        filename, mime_type, payload)
    request = Request(
        f"{API_ROOT}/bot{token}/{method}",
        data=body,
        headers={"Content-Type": content_type},
        method="POST",
    )
    try:
        with opener(request, timeout=TIMEOUT_SECONDS) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        # Never include the request URL: it contains the bot token.
        raise TelegramPublishError(f"Telegram вернул HTTP {exc.code}.") from None
    except (URLError, TimeoutError, OSError):
        raise TelegramPublishError("Не удалось связаться с Telegram. Проверьте сеть и повторите позже.") from None
    except (ValueError, UnicodeDecodeError):
        raise TelegramPublishError("Telegram вернул некорректный ответ.") from None
    if not isinstance(result, dict) or not result.get("ok"):
        description = result.get("description", "неизвестная ошибка") if isinstance(result, dict) else "некорректный ответ"
        raise TelegramPublishError(f"Telegram отклонил публикацию: {str(description)[:180]}")
    return result


def publish_telegram(
    job: dict[str, Any],
    *,
    media_root: str | Path,
    db_path: str | Path | None = None,
    token: str | None = None,
    chat_id: str | None = None,
    opener: Callable[..., Any] = urlopen,
) -> dict[str, Any]:
    """Publish one Telegram job. This function performs a real network send.

    Requires PUBLISHING_TELEGRAM_BOT_TOKEN and PUBLISHING_TELEGRAM_CHAT_ID
    unless values are passed explicitly by trusted application code.
    """
    token = token or os.getenv("PUBLISHING_TELEGRAM_BOT_TOKEN")
    chat_id = chat_id or os.getenv("PUBLISHING_TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise TelegramPublishError(
            "Не заданы PUBLISHING_TELEGRAM_BOT_TOKEN и PUBLISHING_TELEGRAM_CHAT_ID."
        )
    if job.get("platform") != "telegram":
        raise TelegramPublishError("Telegram-адаптер получил задачу другой площадки.")

    text = "\n\n".join(part for part in (
        str(job.get("title") or "").strip(),
        str(job.get("caption") or "").strip(),
    ) if part)
    if not text:
        raise TelegramPublishError("Добавьте заголовок или текст публикации.")

    fields = {"chat_id": str(chat_id)}
    media_key = job.get("media_key")
    if not media_key:
        if len(text) > MAX_TEXT_LENGTH:
            raise TelegramPublishError("Текст превышает лимит Telegram в 4096 символов.")
        fields["text"] = text
        fields["disable_web_page_preview"] = "false"
        method = "sendMessage"
        file_info = None
    else:
        database = db_path or os.getenv("PUBLISHING_DB_PATH", "data/publishing.sqlite3")
        with connect(database) as conn:
            media = conn.execute(
                "SELECT stored_name, mime_type FROM publishing_media WHERE media_key=?",
                (media_key,),
            ).fetchone()
        if media is None:
            raise TelegramPublishError("Медиафайл публикации не найден в базе.")
        path = resolve_media_path(media_root, str(media["stored_name"]))
        mime_type = str(media["mime_type"])
        if mime_type.startswith("image/"):
            method = "sendPhoto"
            file_field = "photo"
        elif mime_type.startswith("video/"):
            method = "sendVideo"
            file_field = "video"
        else:
            raise TelegramPublishError("Telegram-адаптер поддерживает изображения и видео.")
        if len(text) > MAX_CAPTION_LENGTH:
            raise TelegramPublishError("Подпись к фото/видео превышает лимит Telegram в 1024 символа.")
        if text:
            fields["caption"] = text
        file_info = (path.name, mime_type, path.read_bytes())

    result = _api_call(token, method, fields, file_info, opener=opener)
    message = result.get("result") or {}
    return {
        "remote_post_id": str(message.get("message_id", "")) or None,
        "remote_url": None,
    }
