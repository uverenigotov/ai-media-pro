"""Schema-validated, Instagram-only Metricool scheduling helpers."""
from __future__ import annotations

import json
from datetime import datetime
from io import BytesIO
from typing import Any, Mapping
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from publishing.metricool_mcp import MCPTool, MetricoolMCPError

MAX_INSTAGRAM_CAROUSEL_ITEMS = 10


def _normal(value: str) -> str:
    return "".join(ch for ch in str(value).casefold() if ch.isalnum())


def _brand_id(brand: Mapping[str, Any]) -> str:
    for key in ("blogId", "blog_id", "blogID", "brand_id", "brandId", "id"):
        value = brand.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    raise MetricoolMCPError("Metricool не вернул идентификатор бренда для Instagram.")


def brand_identifier(brand: Mapping[str, Any]) -> str:
    return _brand_id(brand)


def find_instagram_brand(
    brands: list[dict[str, Any]],
    preferred_name: str = "Армавиртелеремонт",
) -> dict[str, Any]:
    connected = [
        brand for brand in brands
        if isinstance(brand, dict)
        and isinstance(brand.get("networksData"), Mapping)
        and bool(brand["networksData"].get("instagramData"))
    ]
    if not connected:
        raise MetricoolMCPError("В Metricool не найден бренд с подключённым Instagram.")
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
        "В Metricool найдено несколько брендов с Instagram. "
        f"Нужно однозначно выбрать бренд: {names}."
    )


def validate_instagram_brand_timezone(
    brand: Mapping[str, Any],
    timezone_name: str,
) -> str:
    brand_timezone = str(brand.get("timezone") or "").strip()
    if not brand_timezone:
        raise MetricoolMCPError(
            "Metricool не вернул часовой пояс Instagram-бренда. Планирование остановлено."
        )
    if str(timezone_name or "").strip() != brand_timezone:
        raise MetricoolMCPError(
            f"Часовой пояс задания ({timezone_name}) не совпадает с часовым поясом "
            f"бренда Metricool ({brand_timezone}). Выберите {brand_timezone}."
        )
    try:
        ZoneInfo(brand_timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise MetricoolMCPError("Metricool вернул некорректный часовой пояс бренда.") from None
    return brand_timezone


def validate_instagram_media(data: bytes, mime_type: str) -> str:
    """Validate actual image/video container bytes; return 'image' or 'video'."""
    mime = str(mime_type or "").lower()
    if not isinstance(data, bytes) or not data:
        raise ValueError("Файл Instagram пустой или недоступен.")
    if mime in {"image/jpeg", "image/png", "image/webp"}:
        try:
            from PIL import Image
            with Image.open(BytesIO(data)) as image:
                expected = {
                    "image/jpeg": "JPEG",
                    "image/png": "PNG",
                    "image/webp": "WEBP",
                }[mime]
                if image.format != expected:
                    raise ValueError("Содержимое изображения не совпадает с MIME-типом.")
                image.verify()
        except ValueError:
            raise
        except Exception:
            raise ValueError("Не удалось проверить изображение Instagram. Выберите исправный JPG, PNG или WEBP.") from None
        return "image"
    if mime in {"video/mp4", "video/quicktime"}:
        if b"ftyp" not in data[:65536]:
            raise ValueError("Видеофайл не прошёл проверку MP4/MOV-контейнера.")
        return "video"
    raise ValueError("Для Instagram поддерживаются JPG, PNG, WEBP, MP4 и MOV.")


def validate_instagram_media_set(media_items: list[tuple[bytes, str]]) -> str:
    """Validate a single image/video or an image-only carousel of up to ten items."""
    if not media_items:
        raise ValueError("Для публикации Instagram добавьте изображение или видео.")
    if len(media_items) > MAX_INSTAGRAM_CAROUSEL_ITEMS:
        raise ValueError("Карусель Instagram может содержать не более 10 изображений или видео.")
    kinds = [validate_instagram_media(data, mime_type) for data, mime_type in media_items]
    if len(kinds) > 1 and any(kind != "image" for kind in kinds):
        raise ValueError("В этой версии карусель Instagram поддерживает несколько изображений; видео оставлено отдельной публикацией Reel.")
    if len(set(kinds)) != 1:
        raise ValueError("Не удалось определить единый формат вложений Instagram.")
    return kinds[0]


def _local_datetime(scheduled_at_utc: str, timezone_name: str) -> str:
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"Неизвестный часовой пояс: {timezone_name}") from None
    value = datetime.fromisoformat(str(scheduled_at_utc).replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("Время публикации должно содержать часовой пояс.")
    return value.astimezone(zone).isoformat(timespec="seconds")


def build_instagram_schedule_arguments(
    tool: MCPTool,
    brand: Mapping[str, Any],
    *,
    scheduled_at_utc: str,
    timezone_name: str,
    text: str,
    media_url: str | list[str],
    media_kind: str,
) -> dict[str, Any]:
    """Build the current Metricool MCP createScheduledPost info payload safely."""
    schema = tool.input_schema or {}
    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        raise MetricoolMCPError("Metricool не вернул схему аргументов инструмента планирования.")
    if not str(tool.name).casefold().endswith("createscheduledpost") and "schedule" not in str(tool.name).casefold():
        raise MetricoolMCPError("Найденный инструмент Metricool не распознан как планирование публикаций.")
    kind = str(media_kind or "").casefold()
    if kind not in {"image", "video"}:
        raise ValueError("Для Instagram неизвестный тип медиа.")
    raw_urls = [media_url] if isinstance(media_url, str) else list(media_url or [])
    urls = [str(item or "").strip() for item in raw_urls]
    if not urls:
        raise ValueError("Для Instagram не переданы ссылки на вложения.")
    if kind == "video" and len(urls) != 1:
        raise ValueError("Видео Instagram публикуется отдельным Reel; несколько видео в одной публикации не поддерживаются.")
    if kind == "image" and len(urls) > MAX_INSTAGRAM_CAROUSEL_ITEMS:
        raise ValueError("Карусель Instagram может содержать не более 10 изображений.")
    for url in urls:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Для Metricool разрешены только прямые HTTPS-ссылки на вложения.")
    brand_id = _brand_id(brand)
    local_date = _local_datetime(scheduled_at_utc, timezone_name)
    local_publication_time = datetime.fromisoformat(local_date).replace(tzinfo=None)
    info_payload = {
        "autoPublish": True,
        "descendants": [],
        "draft": False,
        "hasNotReadNotes": False,
        "media": urls,
        "providers": [{
            "network": "instagram",
            "instagramData": {
                "type": "REEL" if kind == "video" else "POST",
                "showReelOnFeed": True,
            },
        }],
        "publicationDate": {
            "dateTime": local_publication_time.isoformat(timespec="seconds"),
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
            value: Any = brand_id
            if prop_schema.get("type") == "integer":
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    raise MetricoolMCPError("ID бренда Metricool не соответствует числовому типу.") from None
            arguments[key] = value
        elif normalized == "date":
            arguments[key] = local_date
        elif normalized == "info":
            arguments[key] = (
                json.dumps(info_payload, ensure_ascii=False)
                if prop_schema.get("type") == "string"
                else info_payload
            )
    missing = sorted(required - set(arguments))
    if missing:
        raise MetricoolMCPError(
            "Metricool требует неподдерживаемые поля планирования Instagram: "
            + ", ".join(missing)
        )
    if not any(_normal(key) == "info" for key in arguments):
        raise MetricoolMCPError("Схема Metricool не содержит поля info для параметров публикации.")
    return arguments
