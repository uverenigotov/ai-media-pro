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

from publishing.store import PUBLISHING_DEFAULT_HASHTAGS, ensure_publishing_hashtags
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class TelegramAdapterError(RuntimeError):
    """Safe, user-displayable Telegram delivery error."""


def _secret_value(name: str) -> str:
    """Read Streamlit Secrets first, then use environment variables as fallback.

    Streamlit Cloud Secrets are the source of truth for deployed Publishing
    configuration. This also keeps Telegram consistent with media_store.
    """
    try:
        import streamlit as st

        value = st.secrets.get(name)
        if value is not None:
            value = str(value).strip()
            if value:
                return value
    except Exception:
        # Outside Streamlit, or when no secrets.toml is configured.
        pass

    return os.getenv(name, "").strip()


def _telegram_error_message(error_code: int | None, *, checking: bool) -> str:
    """Map Telegram API errors to safe, actionable messages without leaking details."""
    prefix = "Проверка Telegram: " if checking else "Публикация Telegram: "
    if error_code == 400:
        detail = "Telegram отклонил параметры запроса. Проверьте chat ID и настройки чата."
    elif error_code == 401:
        detail = "Telegram отклонил токен Publishing-бота. Проверьте секрет PUBLISHING_TELEGRAM_BOT_TOKEN."
    elif error_code == 403:
        detail = "У Publishing-бота нет доступа к выбранному чату или каналу."
    elif error_code == 404:
        detail = "Метод Telegram API или указанный чат не найден. Проверьте настройки подключения."
    elif error_code == 429:
        detail = "Telegram временно ограничил запросы. Повторите проверку позже."
    elif error_code is not None and error_code >= 500:
        detail = "Сервис Telegram временно недоступен. Повторите попытку позже."
    else:
        detail = "Telegram не подтвердил запрос. Проверьте подключение и журнал диагностики."
    return prefix + detail


def _read_api_response(response: Any, *, checking: bool) -> dict[str, Any]:
    """Decode a successful Telegram HTTP response and validate its Bot API envelope."""
    try:
        payload = json.loads(response.read().decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError) as exc:
        action = "проверки" if checking else "публикации"
        raise TelegramAdapterError(
            f"Telegram вернул некорректный ответ при {action} подключения."
        ) from exc
    if not isinstance(payload, dict):
        raise TelegramAdapterError("Telegram вернул ответ неожиданного формата.")
    if not payload.get("ok"):
        raise TelegramAdapterError(
            _telegram_error_message(payload.get("error_code"), checking=checking)
        )
    return payload


def _open_api_request(
    request: Request,
    *,
    timeout: int,
    opener: Callable[..., Any] | None,
    checking: bool,
) -> dict[str, Any]:
    """Perform a Bot API request while preserving HTTP status diagnostics."""
    try:
        with (opener or urlopen)(request, timeout=timeout) as response:
            return _read_api_response(response, checking=checking)
    except HTTPError as exc:
        # HTTPError subclasses URLError: catch it first and inspect Telegram's
        # JSON response rather than collapsing 401/403/429 into a network error.
        try:
            payload = json.loads(exc.read().decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, AttributeError, OSError):
            payload = {}
        code = payload.get("error_code") if isinstance(payload, dict) else None
        raise TelegramAdapterError(
            _telegram_error_message(code or exc.code, checking=checking)
        ) from exc
    except (URLError, TimeoutError, OSError) as exc:
        action = "проверить" if checking else "подтвердить"
        noun = "подключение" if checking else "публикацию"
        raise TelegramAdapterError(
            f"Не удалось {action} {noun} через Telegram API. Проверьте сетевое соединение Streamlit."
        ) from exc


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
    payload = _open_api_request(
        request, timeout=15, opener=opener, checking=True
    )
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
    chat_type = chat.get("type")
    if chat_type == "channel":
        # Channels require an administrator with the explicit post permission.
        allowed = status == "creator" or (status == "administrator" and member.get("can_post_messages") is True)
    elif chat_type in {"group", "supergroup"}:
        # Ordinary members may send by default. Telegram exposes can_send_messages
        # only for restricted members, so requiring it for status=member is wrong.
        allowed = (
            status in {"administrator", "creator", "member"}
            or (
                status == "restricted"
                and member.get("is_member") is True
                and member.get("can_send_messages") is True
            )
        )
    else:
        allowed = False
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



def _telegram_length(text: str) -> int:
    """Count UTF-16 code units conservatively for Telegram's text limits."""
    return len(text.encode("utf-16-le")) // 2


def fit_telegram_caption(text: str, limit: int = 1024) -> str:
    """Shorten a media caption without cutting words and keep the standard tags/phone."""
    import re

    value = ensure_publishing_hashtags(str(text or "").strip())
    if _telegram_length(value) <= limit:
        return value

    tags = [
        tag for tag in PUBLISHING_DEFAULT_HASHTAGS
        if re.search(r"(?<!\w)" + re.escape(tag) + r"(?!\w)", value, flags=re.IGNORECASE)
    ]
    body = value
    for tag in tags:
        body = re.sub(r"(?<!\w)" + re.escape(tag) + r"(?!\w)", "", body, flags=re.IGNORECASE)

    phone_match = re.search(r"(?<!\w)(?:\+7|8)[\s().-]*\d(?:[\s().-]*\d){9,10}(?!\w)", body)
    phone = phone_match.group(0).strip() if phone_match else ""
    if phone_match:
        body = body[:phone_match.start()] + body[phone_match.end():]

    suffix_parts = ([phone] if phone else []) + tags
    suffix = " ".join(part for part in suffix_parts if part)
    separator = "\n\n" if suffix else ""
    ellipsis = "…"
    budget = limit - _telegram_length(separator + suffix) - _telegram_length(ellipsis)
    if budget < 1:
        raise TelegramAdapterError("Не удалось сохранить обязательные данные в подписи Telegram до 1024 символов.")

    prefix = ""
    for char in body:
        if _telegram_length(prefix + char) > budget:
            break
        prefix += char
    sentence_ends = [m.end() for m in re.finditer(r"[.!?…](?:[\s\n]|$)", prefix)]
    if sentence_ends and sentence_ends[-1] >= int(len(prefix) * 0.55):
        prefix = prefix[:sentence_ends[-1]].rstrip()
    else:
        boundary = prefix.rfind(" ")
        if boundary >= int(len(prefix) * 0.55):
            prefix = prefix[:boundary].rstrip()
        else:
            prefix = prefix.rstrip()

    result = prefix + ellipsis + (separator + suffix if suffix else "")
    if _telegram_length(result) > limit:
        raise TelegramAdapterError("Не удалось подготовить подпись Telegram в пределах 1024 символов.")
    return result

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
        text = fit_telegram_caption(text, limit=1024)
        if _telegram_length(text) > 1024:
            raise TelegramAdapterError("Подпись Telegram всё ещё превышает лимит 1024 символа после автоматического сокращения.")
        body, boundary = _multipart(
            {"chat_id": destination, "caption": text},
            file_field, path.name, mime_type, path.read_bytes(),
        )
        content_type = f"multipart/form-data; boundary={boundary}"
    else:
        text = fit_telegram_caption(text, limit=1024)
        if _telegram_length(text) > 1024:
            raise TelegramAdapterError("Текст Telegram всё ещё превышает лимит 1024 символа после автоматического сокращения.")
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
    payload = _open_api_request(
        request, timeout=timeout, opener=send, checking=False
    )

    result = payload.get("result") or {}
    return {
        "message_id": result.get("message_id"),
        "chat_id": (result.get("chat") or {}).get("id"),
        "platform": "telegram",
    }
