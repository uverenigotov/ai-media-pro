"""YouTube video and Shorts scheduling helpers for Metricool."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Mapping
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from publishing.metricool_mcp import MCPTool, MetricoolMCPError


def _normal(value: str) -> str:
    return "".join(ch for ch in str(value).casefold() if ch.isalnum())


def _brand_id(brand: Mapping[str, Any]) -> str:
    for key in ("blogId", "blog_id", "blogID", "brand_id", "brandId", "id"):
        value = brand.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    raise MetricoolMCPError("Metricool не вернул идентификатор YouTube-бренда.")


def find_youtube_brand(
    brands: list[dict[str, Any]],
    preferred_name: str = "Армавиртелеремонт",
) -> dict[str, Any]:
    connected = [
        brand for brand in brands
        if isinstance(brand, dict)
        and isinstance(brand.get("networksData"), Mapping)
        and bool(brand["networksData"].get("youtubeData"))
    ]
    if not connected:
        raise MetricoolMCPError("В Metricool не найден бренд с подключённым YouTube.")
    preferred = [
        brand for brand in connected
        if str(brand.get("label") or brand.get("name") or "").strip().casefold()
        == preferred_name.casefold()
    ]
    if len(preferred) == 1:
        return preferred[0]
    if len(connected) == 1:
        return connected[0]
    names = ", ".join(
        str(item.get("label") or item.get("name") or _brand_id(item))
        for item in connected
    )
    raise MetricoolMCPError(
        "В Metricool найдено несколько брендов с YouTube. "
        f"Нужно однозначно выбрать бренд: {names}."
    )


def validate_youtube_brand_timezone(brand: Mapping[str, Any], timezone_name: str) -> str:
    brand_timezone = str(brand.get("timezone") or "").strip()
    if not brand_timezone:
        raise MetricoolMCPError("Metricool не вернул часовой пояс YouTube-бренда.")
    if str(timezone_name or "").strip() != brand_timezone:
        raise MetricoolMCPError(
            f"Часовой пояс задания ({timezone_name}) не совпадает с часовым поясом "
            f"бренда Metricool ({brand_timezone})."
        )
    try:
        ZoneInfo(brand_timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise MetricoolMCPError("Metricool вернул некорректный часовой пояс YouTube.") from None
    return brand_timezone


def validate_youtube_video(data_prefix: bytes, mime_type: str, file_size: int) -> None:
    """Check declared video type and a small file prefix without loading a large video into RAM."""
    mime = str(mime_type or "").lower()
    if mime not in {"video/mp4", "video/quicktime"}:
        raise ValueError("Для YouTube выберите видео MP4 или MOV.")
    if not data_prefix or int(file_size or 0) <= 0:
        raise ValueError("Видеофайл YouTube пустой или недоступен.")
    if b"ftyp" not in data_prefix[:65536]:
        raise ValueError("Видеофайл не прошёл проверку MP4/MOV-контейнера.")


def build_youtube_schedule_arguments(
    tool: MCPTool,
    brand: Mapping[str, Any],
    *,
    scheduled_at_utc: str,
    timezone_name: str,
    title: str,
    text: str,
    media_url: str,
    video_type: str,
    privacy: str = "unlisted",
    made_for_kids: bool,
    is_ai_generated_content: bool = False,
) -> dict[str, Any]:
    """Build Metricool's createScheduledPost arguments for one YouTube video."""
    schema = tool.input_schema or {}
    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        raise MetricoolMCPError("Metricool не вернул схему аргументов инструмента планирования.")
    if not str(tool.name).casefold().endswith("createscheduledpost"):
        raise MetricoolMCPError("Найденный инструмент Metricool не распознан как планирование публикаций.")
    clean_title = str(title or "").strip()
    if not clean_title:
        raise ValueError("Для YouTube обязательно укажите заголовок видео.")
    if video_type not in {"video", "short"}:
        raise ValueError("Тип YouTube должен быть video или short.")
    if privacy not in {"public", "unlisted", "private"}:
        raise ValueError("Неизвестный режим доступа YouTube.")
    if not isinstance(made_for_kids, bool):
        raise ValueError("Укажите, предназначено ли видео для детей.")
    parsed = urlsplit(str(media_url or "").strip())
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Для Metricool разрешены только прямые HTTPS-ссылки на видео.")

    local_value = datetime.fromisoformat(str(scheduled_at_utc).replace("Z", "+00:00"))
    if local_value.tzinfo is None:
        raise ValueError("Время публикации должно содержать часовой пояс.")
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"Неизвестный часовой пояс: {timezone_name}") from None
    local_date = local_value.astimezone(zone)
    info_payload = {
        "autoPublish": True,
        "descendants": [],
        "draft": False,
        "hasNotReadNotes": False,
        "media": [str(media_url).strip()],
        "providers": [{
            "network": "youtube",
            "youtubeData": {
                "title": clean_title,
                "type": video_type,
                "privacy": privacy,
                "madeForKids": made_for_kids,
                "isAiGeneratedContent": bool(is_ai_generated_content),
            },
        }],
        "publicationDate": {
            "dateTime": local_date.replace(tzinfo=None).isoformat(timespec="seconds"),
            "timezone": timezone_name,
        },
        "shortener": False,
        "text": str(text or "").strip(),
    }
    arguments: dict[str, Any] = {}
    required = set(schema.get("required") or [])
    for key, prop in properties.items():
        normalized = _normal(key)
        prop_schema = prop if isinstance(prop, Mapping) else {}
        if normalized in {"blogid", "brandid"}:
            value: Any = _brand_id(brand)
            if prop_schema.get("type") == "integer":
                value = int(value)
            arguments[key] = value
        elif normalized == "date":
            arguments[key] = local_date.isoformat(timespec="seconds")
        elif normalized == "info":
            arguments[key] = json.dumps(info_payload, ensure_ascii=False) if prop_schema.get("type") == "string" else info_payload
    missing = sorted(required - set(arguments))
    if missing:
        raise MetricoolMCPError("Metricool требует неподдерживаемые поля планирования YouTube: " + ", ".join(missing))
    if not any(_normal(key) == "info" for key in arguments):
        raise MetricoolMCPError("Схема Metricool не содержит поля info для параметров публикации.")
    return arguments


def youtube_request_fingerprint(
    job_id: str, brand_id: str, scheduled_at_utc: str, title: str, text: str,
    media_sha256: str, video_type: str, privacy: str, made_for_kids: bool,
    is_ai_generated_content: bool,
) -> str:
    payload = json.dumps(
        [job_id, brand_id, scheduled_at_utc, title, text, media_sha256,
         video_type, privacy, made_for_kids, is_ai_generated_content],
        ensure_ascii=False, separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
