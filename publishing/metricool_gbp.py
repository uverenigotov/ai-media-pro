"""Safe Google Business Profile scheduling through the existing Metricool MCP connection."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from io import BytesIO
from urllib.parse import urlsplit
from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from publishing.metricool_mcp import MCPTool, MetricoolMCPError


_GBP_NETWORK_ALIASES = {
    "gmb", "googlebusiness", "googlebusinessprofile", "googlemybusiness",
}


def _normal(value: str) -> str:
    return "".join(ch for ch in str(value).casefold() if ch.isalnum())


def _brand_id(brand: Mapping[str, Any]) -> str:
    for key in ("blogId", "blog_id", "blogID", "brand_id", "brandId", "id"):
        value = brand.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    raise MetricoolMCPError("Metricool не вернул идентификатор бренда для планирования.")


def brand_identifier(brand: Mapping[str, Any]) -> str:
    return _brand_id(brand)


def validate_gbp_brand_timezone(brand: Mapping[str, Any], timezone_name: str) -> str:
    """Require the Publisher schedule timezone to match Metricool's brand timezone."""
    brand_timezone = str(brand.get("timezone") or "").strip()
    if not brand_timezone:
        raise MetricoolMCPError(
            "Metricool не вернул часовой пояс бренда. Нельзя безопасно планировать публикацию."
        )
    if str(timezone_name or "").strip() != brand_timezone:
        raise MetricoolMCPError(
            f"Часовой пояс задания ({timezone_name}) не совпадает с часовым поясом "
            f"бренда Metricool ({brand_timezone}). Выберите {brand_timezone} и создайте "
            "новое задание, чтобы время публикации не сместилось."
        )
    return brand_timezone


def find_gbp_brand(brands: list[dict[str, Any]], preferred_name: str = "Армавиртелеремонт") -> dict[str, Any]:
    connected = [
        brand for brand in brands
        if isinstance(brand, dict)
        and bool(brand.get("networksData"))
        and "gmb" in _connected_networks(brand)
    ]
    if not connected:
        raise MetricoolMCPError("В Metricool не найден бренд с подключённым Google Business Profile.")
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
        "В Metricool найдено несколько брендов с Google Business Profile. "
        f"Нужно выбрать бренд в настройках Publisher: {names}."
    )


def _connected_networks(brand: Mapping[str, Any]) -> set[str]:
    networks = brand.get("networksData")
    if not isinstance(networks, Mapping):
        return set()
    return {"gmb"} if networks.get("gbpData") else set()


def _typed_value(schema: Mapping[str, Any], value: Any) -> Any:
    value_type = str(schema.get("type") or "")
    try:
        if value_type == "integer":
            return int(value)
        if value_type == "number":
            return float(value)
        if value_type == "boolean":
            return bool(value)
    except (TypeError, ValueError):
        raise MetricoolMCPError("Идентификатор бренда Metricool не соответствует типу поля API.") from None
    return value


def _gmb_data_value(schema: Mapping[str, Any], post_type: str) -> dict[str, Any]:
    """Build the provider-specific GBP payload only from fields in Metricool's schema."""
    if schema.get("type") != "object":
        raise MetricoolMCPError("Схема Metricool для gmbData имеет неподдерживаемый формат.")
    properties = schema.get("properties") or {}
    if not isinstance(properties, Mapping):
        raise MetricoolMCPError("Metricool вернул некорректную схему gmbData.")
    result: dict[str, Any] = {}
    type_key = next((key for key in properties if _normal(key) in {"type", "posttype"}), None)
    if type_key:
        type_schema = properties[type_key]
        enum = type_schema.get("enum") if isinstance(type_schema, Mapping) else None
        if isinstance(enum, list) and post_type not in enum:
            raise MetricoolMCPError(
                f"Схема Metricool не разрешает тип GBP-публикации «{post_type}»."
            )
        result[type_key] = post_type
    required = set(schema.get("required") or [])
    missing = sorted(required - set(result))
    if missing:
        raise MetricoolMCPError(
            "Metricool требует неподдерживаемые поля gmbData: " + ", ".join(missing)
        )
    return result


def _network_value(schema: Mapping[str, Any], gmb_post_type: str = "publication") -> Any:
    """Choose GBP only when the MCP schema declares a compatible network value."""
    item_schema = schema.get("items") if isinstance(schema.get("items"), Mapping) else {}
    if item_schema.get("type") == "object":
        properties = item_schema.get("properties") or {}
        network_key = next(
            (k for k in properties if _normal(k) in {"network", "provider"}),
            None,
        )
        network_prop = properties.get(network_key) if network_key else None
        if isinstance(network_prop, Mapping):
            value = _network_value(network_prop, gmb_post_type)
            item_args = {network_key: value}
            item_required = set(item_schema.get("required") or [])
            gmb_data_key = next(
                (k for k in properties if _normal(k) in {"gmbdata", "googlebusinessdata"}),
                None,
            )
            if gmb_data_key:
                gmb_schema = properties[gmb_data_key]
                if isinstance(gmb_schema, Mapping) and gmb_schema.get("type") == "object":
                    item_args[gmb_data_key] = _gmb_data_value(gmb_schema, gmb_post_type)
                elif gmb_data_key in item_required:
                    raise MetricoolMCPError(
                        "Metricool требует gmbData в неподдерживаемом формате."
                    )
            missing_item = sorted(item_required - set(item_args))
            if missing_item:
                raise MetricoolMCPError(
                    "Схема Metricool требует неподдерживаемые поля provider: "
                    + ", ".join(missing_item)
                )
            return [item_args]
    if item_schema.get("type") == "string":
        if isinstance(item_schema.get("enum"), list):
            return [_network_value(item_schema, gmb_post_type)]
        return ["gmb"]
    enum = schema.get("enum")
    if isinstance(enum, list):
        for candidate in enum:
            if _normal(str(candidate)) in _GBP_NETWORK_ALIASES:
                return candidate
        raise MetricoolMCPError(
            "Схема Metricool не содержит допустимого значения сети Google Business Profile."
        )
    description = str(schema.get("description") or "").casefold()
    if any(term in description for term in ("google business profile", "google my business", "gmb")):
        return "gmb"
    if schema.get("type") == "string":
        return "gmb"
    if schema.get("type") == "array":
        return ["gmb"]
    raise MetricoolMCPError(
        "Metricool не объявил допустимый идентификатор Google Business Profile "
        "в схеме инструмента планирования. Отправка остановлена."
    )


def _media_values(schema: Mapping[str, Any], media_urls: list[str]) -> list[Any]:
    if schema.get("type") not in {"array", None}:
        raise MetricoolMCPError("Поле media в схеме Metricool не является массивом.")
    item_schema = schema.get("items") if isinstance(schema.get("items"), Mapping) else {}
    if item_schema.get("type") == "object":
        properties = item_schema.get("properties") or {}
        url_key = next((key for key in properties if _normal(key) in {"url", "mediaurl"}), None)
        if not url_key:
            raise MetricoolMCPError("Схема Metricool не указывает поле URL для media.")
        required = set(item_schema.get("required") or [])
        missing = sorted(required - {url_key})
        if missing:
            raise MetricoolMCPError(
                "Схема Metricool требует неподдерживаемые поля media: " + ", ".join(missing)
            )
        return [{url_key: url} for url in media_urls]
    if item_schema.get("type") in {"string", None}:
        return list(media_urls)
    raise MetricoolMCPError("Схема Metricool содержит неподдерживаемый формат media.")


def _utf16_length(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


def prepare_gbp_text(text: str, limit: int = 1500) -> str:
    """Create a concise GBP-specific version while retaining the message and contact details."""
    value = str(text or "").strip()
    if _utf16_length(value) <= limit:
        return value

    raw_units: list[tuple[int, str]] = []
    for line in value.splitlines():
        line = line.strip()
        if not line or line in {"---", "—"}:
            continue
        parts = re.split(r"(?<=[.!?])\\s+", line)
        for part in parts:
            unit = part.strip()
            if unit:
                raw_units.append((len(raw_units), unit))

    if not raw_units:
        return ""

    contact_pattern = re.compile(r"https?://|(?:\\+?\\d[\\d()\\s-]{7,}\\d)")
    cta_pattern = re.compile(r"напиш|позвон|обращ|узнать|свяж|диагност|запиш", re.IGNORECASE)
    topic_pattern = re.compile(
        r"ремонт|телевиз|самсунг|подсвет|матриц|блок питания|материн|раз[ъе]м|"
        r"диагност|стоимост|выгод|замен",
        re.IGNORECASE,
    )

    ranked: list[tuple[int, int, str]] = []
    for index, unit in raw_units:
        score = 0
        if index == 0:
            score += 100
        if contact_pattern.search(unit):
            score += 120
        if cta_pattern.search(unit):
            score += 70
        if topic_pattern.search(unit):
            score += 35
        if index < 4:
            score += 25 - index
        if unit.startswith(("#", "---")):
            score -= 20
        ranked.append((score, index, unit))

    selected: dict[int, str] = {}
    used = 0
    for _score, index, unit in sorted(ranked, key=lambda item: (-item[0], item[1])):
        separator = 1 if selected else 0
        cost = _utf16_length(unit) + separator
        if used + cost <= limit:
            selected[index] = unit
            used += cost
            continue
        remaining = limit - used - separator
        if remaining <= 1 or index in selected:
            continue
        words = unit.split()
        shortened = ""
        for word in words:
            candidate = (shortened + " " + word).strip()
            if _utf16_length(candidate + "…") > remaining:
                break
            shortened = candidate
        if shortened:
            selected[index] = shortened.rstrip(" ,;:-") + "…"
            used += _utf16_length(selected[index]) + separator

    result = " ".join(selected[index] for index in sorted(selected)).strip()
    if _utf16_length(result) > limit:
        # Defensive final guard; cut only at a word boundary.
        words = result.split()
        result = ""
        for word in words:
            candidate = (result + " " + word).strip()
            if _utf16_length(candidate) > limit:
                break
            result = candidate
    return result


def validate_gbp_text(text: str, limit: int = 1500) -> int:
    """Validate GBP publication text using UTF-16 code units, as in browser counters."""
    value = str(text or "")
    length = _utf16_length(value)
    if length > limit:
        raise ValueError(
            f"Текст Google Business Profile превышает лимит {limit} символов "
            f"(сейчас {length}). Сократите текст перед отправкой."
        )
    return length


def _local_datetime(scheduled_at_utc: str, timezone_name: str) -> str:
    try:
        zone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Неизвестный часовой пояс: {timezone_name}") from exc
    value = datetime.fromisoformat(str(scheduled_at_utc).replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("Время публикации должно быть сохранено в UTC с часовым поясом.")
    return value.astimezone(zone).isoformat(timespec="seconds")


def build_gbp_schedule_arguments(
    tool: MCPTool,
    brand: Mapping[str, Any],
    *,
    scheduled_at_utc: str,
    timezone_name: str,
    text: str,
    media_urls: list[str] | None = None,
    media_kind: str = "image",
) -> dict[str, Any]:
    """Build only arguments explicitly supported by the discovered MCP input schema."""
    schema = tool.input_schema or {}
    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        raise MetricoolMCPError("Metricool не вернул схему аргументов инструмента планирования.")

    normalized_media_kind = str(media_kind or "image").lower()
    if normalized_media_kind not in {"image", "video"}:
        raise ValueError("Для Google Business Profile неизвестный тип медиа.")

    # Metricool distinguishes a regular GBP Post from a standalone Photo.
    # A Post requires text and may include one image or video; Photo is media-only.
    clean_text = prepare_gbp_text(text)
    validate_gbp_text(clean_text)
    urls = [str(url).strip() for url in (media_urls or []) if str(url).strip()]
    for url in urls:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Для Metricool разрешены только прямые HTTPS-ссылки на вложения.")
    if normalized_media_kind == "video" and not clean_text:
        raise ValueError("Для публикации видео в Google Business Profile нужен текст поста.")
    if not clean_text and not urls:
        raise ValueError("Для GBP нужна публикация с текстом или медиафайлом.")
    gmb_post_type = "photo" if normalized_media_kind == "image" and urls and not clean_text else "publication"
    args: dict[str, Any] = {}
    required = set(schema.get("required") or [])
    local_date = _local_datetime(scheduled_at_utc, timezone_name)
    brand_id = _brand_id(brand)

    # The current Metricool MCP contract wraps the post payload as JSON in the info field.
    # Support that exact contract as well as compatible direct-argument schemas.
    info_key = next((key for key in properties if _normal(key) == "info"), None)
    if info_key:
        info_schema = properties[info_key]
        local_publication_time = datetime.fromisoformat(local_date).replace(tzinfo=None)
        info_payload = {
            "autoPublish": True,
            "descendants": [],
            "draft": False,
            "hasNotReadNotes": False,
            "media": urls,
            "providers": [{"network": "gmb", "gmbData": {"type": gmb_post_type}}],
            "publicationDate": {
                "dateTime": local_publication_time.isoformat(timespec="seconds"),
                "timezone": timezone_name,
            },
            "shortener": False,
            "text": clean_text,
        }
        for key, prop in properties.items():
            normalized = _normal(key)
            prop_schema = prop if isinstance(prop, Mapping) else {}
            if normalized in {"blogid", "blog_id", "brandid", "brand_id"}:
                args[key] = _typed_value(prop_schema, brand_id)
            elif normalized in {"date", "datetime"}:
                args[key] = _typed_value(prop_schema, local_date)
            elif normalized == "info":
                args[key] = (
                    json.dumps(info_payload, ensure_ascii=False)
                    if prop_schema.get("type") == "string"
                    else info_payload
                )
        missing = sorted(key for key in required if key not in args)
        if missing:
            raise MetricoolMCPError(
                "Metricool требует неподдерживаемые поля инструмента планирования: "
                + ", ".join(missing)
            )
        return args

    aliases = {
        "blogid": brand_id,
        "blog_id": brand_id,
        "brandid": brand_id,
        "brand_id": brand_id,
        "date": local_date,
        "publicationdate": local_date,
        "publication_date": local_date,
        "datetime": local_date,
        "date_time": local_date,
        "timezone": timezone_name,
        "timezonename": timezone_name,
        "timezone_name": timezone_name,
        "text": clean_text,
        "caption": clean_text,
        "content": clean_text,
    }

    network_key = None
    media_key = None
    for key, prop in properties.items():
        normalized = _normal(key)
        prop_schema = prop if isinstance(prop, Mapping) else {}
        if normalized in {"networks", "providers", "socialnetworks", "social_networks", "network"}:
            network_key = key
            args[key] = _network_value(prop_schema, gmb_post_type)
            continue
        if normalized in aliases:
            args[key] = _typed_value(prop_schema, aliases[normalized])
            continue
        if normalized in {"media", "attachments", "mediaurls"}:
            media_key = key
            if urls:
                args[key] = _media_values(prop_schema, urls)
            elif key in required:
                args[key] = []
            continue
        if normalized in {"gmbdata", "googlebusinessdata"}:
            if prop_schema.get("type") == "object":
                args[key] = _gmb_data_value(prop_schema, gmb_post_type)
            elif key in required:
                raise MetricoolMCPError("Metricool требует gmbData в неподдерживаемом формате.")

    missing = sorted(key for key in required if key not in args)
    if not network_key:
        raise MetricoolMCPError("Схема Metricool не содержит поля выбора социальных сетей.")
    if urls and not media_key:
        raise MetricoolMCPError(
            "Инструмент Metricool не объявил поле media. Изображение не будет отправлено."
        )
    if missing:
        raise MetricoolMCPError(
            "Инструмент Metricool требует неподдерживаемые Publisher поля: "
            + ", ".join(missing)
            + ". Отправка остановлена."
        )
    text_keys = [key for key in args if _normal(key) in {"text", "caption", "content"}]
    if clean_text and not text_keys:
        raise MetricoolMCPError("Схема Metricool не содержит поля текста публикации.")
    return args


def validate_gbp_image_bytes(data: bytes, mime_type: str) -> dict[str, int]:
    """Validate an image against Google's published Business Profile photo limits."""
    normalized_mime = str(mime_type or "").lower()
    if normalized_mime not in {"image/jpeg", "image/png"}:
        raise ValueError("Для Google Business Profile подходят только изображения JPG или PNG.")
    if not isinstance(data, bytes) or not 10 * 1024 <= len(data) <= 5 * 1024 * 1024:
        raise ValueError("Размер фото для Google Business Profile должен быть от 10 КБ до 5 МБ.")
    try:
        from PIL import Image
        with Image.open(BytesIO(data)) as image:
            expected_format = "JPEG" if normalized_mime == "image/jpeg" else "PNG"
            if image.format != expected_format:
                raise ValueError("Формат изображения не совпадает с проверенным MIME-типом.")
            width, height = image.size
            image.verify()
    except ValueError:
        raise
    except Exception:
        raise ValueError("Не удалось проверить изображение. Выберите исправный JPG или PNG.") from None
    if width < 250 or height < 250:
        raise ValueError("Минимальный размер фото для Google Business Profile — 250 × 250 пикселей.")
    return {"width": int(width), "height": int(height), "size_bytes": len(data)}


def validate_gbp_video_bytes(data: bytes, mime_type: str) -> dict[str, int]:
    """Validate the supported GBP video container and Metricool's 75 MB size limit.

    Duration and encoded resolution are left to Metricool's upstream validation;
    the Publisher does not guess these values from filenames or MIME metadata.
    """
    normalized_mime = str(mime_type or "").lower()
    if normalized_mime not in {"video/mp4", "video/quicktime", "image/gif"}:
        raise ValueError("Для Google Business Profile подходят MP4, MOV или GIF.")
    if not isinstance(data, bytes) or not data or len(data) > 75 * 1024 * 1024:
        raise ValueError("Размер видео для Google Business Profile не должен превышать 75 МБ.")
    if normalized_mime in {"video/mp4", "video/quicktime"}:
        if len(data) < 12 or data[4:8] != b"ftyp":
            raise ValueError("Файл не прошёл проверку контейнера MP4/MOV.")
    elif not data.startswith((b"GIF87a", b"GIF89a")):
        raise ValueError("Файл не прошёл проверку формата GIF.")
    return {"size_bytes": len(data)}


def find_scheduling_tool(tools: list[MCPTool]) -> MCPTool:
    # Current official Metricool MCP exposes post_schedule_post. Keep older
    # aliases for compatibility with accounts/server versions that still use them.
    candidates = (
        "post_schedule_post",
        "create_scheduled_post",
        "createScheduledPost",
        "schedule_post",
        "schedulePost",
    )
    for name in candidates:
        match = next((tool for tool in tools if tool.name == name), None)
        if match:
            return match
    raise MetricoolMCPError(
        "Metricool не предоставил инструмент post_schedule_post (или совместимый старый вариант). "
        "Проверьте доступность планировщика в подключении MCP."
    )


class MetricoolProviderRejected(MetricoolMCPError):
    """Metricool explicitly rejected the Google Business Profile provider request."""


def parse_schedule_result(result: Mapping[str, Any]) -> dict[str, str]:
    """Extract planner details and reject explicit provider-level failures."""
    found: dict[str, str] = {}
    provider_errors: list[str] = []

    def visit(value: Any) -> None:
        if isinstance(value, Mapping):
            for key, item in value.items():
                normalized = _normal(str(key))
                if normalized in {"plannerurl", "posturl", "url"} and isinstance(item, str):
                    if item.startswith("https://") and not found.get("planner_url"):
                        found["planner_url"] = item
                elif normalized in {"postid", "id", "uuid"} and item is not None:
                    if not found.get("post_id"):
                        found["post_id"] = str(item)
                elif normalized in {"providers", "providerresults"} and isinstance(item, list):
                    for provider in item:
                        if not isinstance(provider, Mapping):
                            continue
                        status = str(provider.get("status") or "").strip().casefold()
                        if status in {"error", "failed", "rejected"}:
                            detail = str(
                                provider.get("detailedStatus")
                                or provider.get("errorCode")
                                or provider.get("status")
                                or "ERROR"
                            ).strip()
                            provider_errors.append(detail[:100])
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, str):
            try:
                decoded = json.loads(value)
            except (TypeError, json.JSONDecodeError):
                return
            visit(decoded)

    visit(result)
    if provider_errors:
        details = ", ".join(dict.fromkeys(provider_errors))
        raise MetricoolProviderRejected(
            "Metricool отклонил публикацию Google Business Profile: " + details
        )
    return found


def request_fingerprint(
    job_id: str,
    brand_id: str,
    scheduled_at_utc: str,
    text: str,
    media_sha256: str = "",
) -> str:
    payload = "\\0".join((job_id, brand_id, scheduled_at_utc, text.strip(), media_sha256.strip()))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
