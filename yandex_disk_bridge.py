"""Secure client for importing images from the AI MEDIA PRO Yandex Disk bridge.

The bridge API key must be supplied by the caller (normally Streamlit Secrets).
Never commit credentials or print request headers.
"""
from __future__ import annotations

import base64
import binascii
import json
import urllib.error
import urllib.request
from typing import Any

ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
MAX_IMAGE_BYTES = 25 * 1024 * 1024
DEFAULT_BRIDGE_URL = "https://functions.yandexcloud.net/d4e2o08spvmfn60pl3dg"


class YandexDiskBridgeError(RuntimeError):
    """Raised when the bridge request or response is invalid."""


def _decode_bridge_response(raw: bytes) -> dict[str, Any]:
    try:
        envelope = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise YandexDiskBridgeError("Мост вернул ответ, который не является JSON.") from exc

    # Yandex Cloud Functions may wrap the function result in an HTTP envelope.
    payload: Any = envelope
    if isinstance(envelope, dict) and isinstance(envelope.get("body"), str):
        try:
            payload = json.loads(envelope["body"])
        except json.JSONDecodeError as exc:
            raise YandexDiskBridgeError("В ответе моста поле body содержит некорректный JSON.") from exc

    if not isinstance(payload, dict):
        raise YandexDiskBridgeError("Неожиданный формат ответа моста.")
    if payload.get("ok") is False or payload.get("error"):
        raise YandexDiskBridgeError(str(payload.get("error") or "Яндекс Диск не вернул файл."))
    return payload


def get_image_from_yandex_disk(
    filename: str,
    *,
    api_key: str,
    bridge_url: str = DEFAULT_BRIDGE_URL,
    timeout: int = 30,
) -> tuple[bytes, str, str]:
    """Return (image bytes, content type, original filename) for a bridge file."""
    clean_name = (filename or "").strip()
    if not clean_name or clean_name in {".", ".."} or "/" in clean_name or "\\" in clean_name:
        raise ValueError("Укажите имя файла без пути к папке.")
    if not api_key or not api_key.strip():
        raise ValueError("Не задан YANDEX_DISK_BRIDGE_API_KEY в секретах приложения.")
    if not bridge_url.startswith("https://"):
        raise ValueError("Адрес моста должен начинаться с https://.")

    request_body = json.dumps(
        {"action": "get", "filename": clean_name},
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        bridge_url,
        data=request_body,
        headers={
            "Content-Type": "application/json",
            "X-API-Key": api_key.strip(),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_IMAGE_BYTES * 2)
            if response.status < 200 or response.status >= 300:
                raise YandexDiskBridgeError(f"Мост вернул HTTP {response.status}.")
    except urllib.error.HTTPError as exc:
        raise YandexDiskBridgeError(f"Мост вернул HTTP {exc.code}.") from exc
    except urllib.error.URLError as exc:
        raise YandexDiskBridgeError(f"Не удалось связаться с Яндекс Диском: {exc.reason}") from exc

    payload = _decode_bridge_response(raw)
    content_type = str(payload.get("content_type", "")).split(";", 1)[0].strip().lower()
    if content_type not in ALLOWED_IMAGE_TYPES:
        raise YandexDiskBridgeError("Получен неподдерживаемый тип файла. Разрешены PNG, JPG, WEBP и GIF.")

    encoded = payload.get("content_base64")
    if not isinstance(encoded, str) or not encoded:
        raise YandexDiskBridgeError("В ответе моста отсутствует content_base64.")
    try:
        image_bytes = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise YandexDiskBridgeError("Мост вернул повреждённые Base64-данные.") from exc

    if not image_bytes:
        raise YandexDiskBridgeError("Получен пустой файл.")
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise YandexDiskBridgeError("Размер изображения превышает 25 МБ.")

    # Verify the actual file signature instead of trusting only the response header.
    signatures = {
        "image/png": image_bytes.startswith(bytes((137, 80, 78, 71, 13, 10, 26, 10))),
        "image/jpeg": image_bytes.startswith(bytes((255, 216, 255))),
        "image/webp": image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP",
        "image/gif": image_bytes.startswith((b"GIF87a", b"GIF89a")),
    }
    if not signatures[content_type]:
        raise YandexDiskBridgeError("Содержимое файла не соответствует заявленному формату.")

    returned_name = str(payload.get("filename") or clean_name)
    return image_bytes, content_type, returned_name


def import_yandex_disk_image(
    db_file: str,
    app_dir: str,
    filename: str,
    *,
    api_key: str,
    bridge_url: str = DEFAULT_BRIDGE_URL,
) -> dict[str, Any]:
    """Download one image through the bridge and save it into the existing media library."""
    from media_library import save_asset_bytes

    image_bytes, content_type, returned_name = get_image_from_yandex_disk(
        filename,
        api_key=api_key,
        bridge_url=bridge_url,
    )
    return save_asset_bytes(
        db_file,
        app_dir,
        image_bytes,
        original_name=returned_name,
        mime_type=content_type,
        source="Яндекс Диск",
    )
