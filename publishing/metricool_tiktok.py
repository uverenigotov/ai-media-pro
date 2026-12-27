"""TikTok-specific Metricool scheduling helpers (video and photo carousel)."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from io import BytesIO
from typing import Any, Mapping
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from publishing.metricool_mcp import MCPTool, MetricoolMCPError

MAX_TIKTOK_PHOTOS = 35
MAX_TIKTOK_PHOTO_BYTES = 20 * 1024 * 1024
MAX_TIKTOK_VIDEO_BYTES = 500 * 1024 * 1024
ALLOWED_TIKTOK_IMAGES = {"image/jpeg": "JPEG", "image/webp": "WEBP"}
ALLOWED_TIKTOK_VIDEOS = {"video/mp4", "video/quicktime"}


def _normal(value: str) -> str:
    return "".join(ch for ch in str(value).casefold() if ch.isalnum())


def _brand_id(brand: Mapping[str, Any]) -> str:
    for key in ("blogId", "blog_id", "blogID", "brand_id", "brandId", "id"):
        value = brand.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    raise MetricoolMCPError("Metricool не вернул идентификатор бренда TikTok.")


def find_tiktok_brand(
    brands: list[dict[str, Any]],
    preferred_name: str = "Армавиртелеремонт",
) -> dict[str, Any]:
    connected = [
        brand for brand in brands
        if isinstance(brand, dict)
        and isinstance(brand.get("networksData"), Mapping)
        and bool(brand["networksData"].get("tiktokData"))
    ]
    if not connected:
        raise MetricoolMCPError("В Metricool не найден бренд с подключённым TikTok.")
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
        "В Metricool найдено несколько брендов с TikTok. "
        f"Нужно однозначно выбрать бренд: {names}."
    )


def validate_tiktok_brand_timezone(brand: Mapping[str, Any], timezone_name: str) -> str:
    brand_timezone = str(brand.get("timezone") or "").strip()
    if not brand_timezone:
        raise MetricoolMCPError("Metricool не вернул часовой пояс TikTok-бренда.")
    if str(timezone_name or "").strip() != brand_timezone:
        raise MetricoolMCPError(
            f"Часовой пояс задания ({timezone_name}) не совпадает с часовым поясом "
            f"бренда Metricool ({brand_timezone})."
        )
    try:
        ZoneInfo(brand_timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise MetricoolMCPError("Metricool вернул некорректный часовой пояс TikTok.") from None
    return brand_timezone


def validate_tiktok_media(data: bytes, mime_type: str) -> str:
    """Validate the actual file signature/container and Metricool's TikTok limits."""
    mime = str(mime_type or "").lower()
    if not isinstance(data, bytes) or not data:
        raise ValueError("Файл TikTok пустой или недоступен.")
    if mime in ALLOWED_TIKTOK_IMAGES:
        if len(data) > MAX_TIKTOK_PHOTO_BYTES:
            raise ValueError("Изображение TikTok не должно превышать 20 МБ.")
        try:
            from PIL import Image
            with Image.open(BytesIO(data)) as image:
                if image.format != ALLOWED_TIKTOK_IMAGES[mime]:
                    raise ValueError("Содержимое изображения не совпадает с MIME-типом.")
                if max(image.width, image.height) > 1920 or min(image.width, image.height) > 1080:
                    raise ValueError("Для фотокарусели TikTok максимальное разрешение — 1080p (до 1920×1080 или 1080×1920).")
                image.verify()
        except ValueError:
            raise
        except Exception:
            raise ValueError("Не удалось проверить изображение TikTok. Используйте исправный JPG или WEBP.") from None
        return "image"
    if mime in ALLOWED_TIKTOK_VIDEOS:
        if len(data) > MAX_TIKTOK_VIDEO_BYTES:
            raise ValueError("Видео TikTok не должно превышать 500 МБ.")
        if b"ftyp" not in data[:65536]:
            raise ValueError("Видеофайл не прошёл проверку MP4/MOV-контейнера.")
        return "video"
    raise ValueError("TikTok поддерживает фотокарусель JPG/WEBP и видео MP4/MOV. PNG не поддерживается.")


def validate_tiktok_media_set(media_items: list[tuple[bytes, str]]) -> str:
    if not media_items:
        raise ValueError("Для публикации TikTok добавьте видео или фотографии.")
    kinds = [validate_tiktok_media(data, mime) for data, mime in media_items]
    if len(set(kinds)) != 1:
        raise ValueError("TikTok не позволяет смешивать фотографии и видео в одной публикации.")
    if kinds[0] == "video" and len(kinds) != 1:
        raise ValueError("В одной публикации TikTok разрешено только одно видео.")
    if kinds[0] == "image" and len(kinds) > MAX_TIKTOK_PHOTOS:
        raise ValueError("Фотокарусель TikTok может содержать не более 35 изображений.")
    return kinds[0]


def build_tiktok_schedule_arguments(
    tool: MCPTool,
    brand: Mapping[str, Any],
    *,
    scheduled_at_utc: str,
    timezone_name: str,
    text: str,
    title: str | None = None,
    media_urls: list[str],
    media_kind: str,
    auto_publish: bool = True,
) -> dict[str, Any]:
    """Build Metricool's createScheduledPost arguments using its discovered schema."""
    schema = tool.input_schema or {}
    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        raise MetricoolMCPError("Metricool не вернул схему аргументов инструмента планирования.")
    if not str(tool.name).casefold().endswith("createscheduledpost"):
        raise MetricoolMCPError("Найденный инструмент Metricool не распознан как планирование публикаций.")
    if media_kind not in {"image", "video"} or not media_urls:
        raise ValueError("Не определён формат медиа для TikTok.")
    if not str(title or text or "").strip():
        raise ValueError("Для TikTok укажите заголовок или текст подписи.")
    if media_kind == "video" and len(media_urls) != 1:
        raise ValueError("В одной публикации TikTok разрешено только одно видео.")
    if media_kind == "image" and not 1 <= len(media_urls) <= MAX_TIKTOK_PHOTOS:
        raise ValueError("Фотокарусель TikTok должна содержать от 1 до 35 изображений.")
    for url in media_urls:
        parsed = urlsplit(str(url or "").strip())
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Для Metricool разрешены только прямые HTTPS-ссылки на вложения.")

    local_value = datetime.fromisoformat(str(scheduled_at_utc).replace("Z", "+00:00"))
    if local_value.tzinfo is None:
        raise ValueError("Время публикации должно содержать часовой пояс.")
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"Неизвестный часовой пояс: {timezone_name}") from None
    local_date = local_value.astimezone(zone)
    info_payload = {
        "autoPublish": bool(auto_publish),
        "descendants": [],
        "draft": False,
        "hasNotReadNotes": False,
        "media": list(media_urls),
        "providers": [{
            "network": "tiktok",
            "tiktokData": {
                "disableComment": False,
                "disableDuet": False,
                "disableStitch": False,
                "privacyOption": "PUBLIC_TO_EVERYONE",
                "commercialContentThirdParty": False,
                "commercialContentOwnBrand": False,
                "title": str(title or text or "").strip(),
                "autoAddMusic": False,
                "photoCoverIndex": 0,
                "isAigc": False,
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
        raise MetricoolMCPError("Metricool требует неподдерживаемые поля планирования TikTok: " + ", ".join(missing))
    if not any(_normal(key) == "info" for key in arguments):
        raise MetricoolMCPError("Схема Metricool не содержит поля info для параметров публикации.")
    return arguments


def tiktok_request_fingerprint(
    job_id: str, brand_id: str, scheduled_at_utc: str, text: str, media_sha256: list[str], media_kind: str
) -> str:
    payload = json.dumps(
        [job_id, brand_id, scheduled_at_utc, text, media_sha256, media_kind],
        ensure_ascii=False, separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
