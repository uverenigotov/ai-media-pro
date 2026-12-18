"""Universal read-only client for the AI MEDIA PRO Yandex Disk bridge."""
from __future__ import annotations

import base64
import binascii
import json
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

DEFAULT_BRIDGE_URL = "https://functions.yandexcloud.net/d4e2o08spvmfn60pl3dg"
MAX_FILE_BYTES = 500 * 1024 * 1024
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
VIDEO_TYPES = {"video/mp4", "video/quicktime", "video/x-msvideo", "video/x-matroska", "video/webm"}
AUDIO_TYPES = {"audio/mpeg", "audio/wav", "audio/x-wav", "audio/vnd.wave",
               "audio/mp4", "audio/aac", "audio/ogg", "audio/flac"}
ALLOWED_FILE_TYPES = IMAGE_TYPES | VIDEO_TYPES | AUDIO_TYPES | {
    "application/xml", "text/xml", "application/json", "text/csv",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "text/plain",
}
EXTENSION_MIME_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webp": "image/webp", ".gif": "image/gif",
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime",
    ".avi": "video/x-msvideo", ".mkv": "video/x-matroska", ".webm": "video/webm",
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4",
    ".aac": "audio/aac", ".ogg": "audio/ogg", ".flac": "audio/flac",
    ".xml": "application/xml", ".json": "application/json", ".csv": "text/csv",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
}


class YandexDiskBridgeError(RuntimeError):
    """Raised when the bridge request or response is invalid."""


def _validated_yandex_download_url(value: str) -> str:
    """Only follow HTTPS download links hosted by Yandex Disk."""
    parsed = urlparse(str(value or ""))
    host = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:
        port = -1
    if (
        parsed.scheme != "https"
        or not host.endswith((".yandex.ru", ".yandex.net"))
        or parsed.username
        or parsed.password
        or parsed.fragment
        or port not in (None, 443)
    ):
        raise YandexDiskBridgeError("Мост не вернул безопасную HTTPS-ссылку скачивания Яндекс Диска.")
    return str(value)


def _decode_bridge_response(raw: bytes) -> dict[str, Any]:
    try:
        envelope = json.loads(raw.decode("utf-8"))
        payload = envelope
        if isinstance(envelope, dict) and isinstance(envelope.get("body"), str):
            payload = json.loads(envelope["body"])
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise YandexDiskBridgeError("Мост вернул некорректный JSON.") from exc
    if not isinstance(payload, dict):
        raise YandexDiskBridgeError("Неожиданный формат ответа моста.")
    if payload.get("ok") is False or payload.get("error"):
        raise YandexDiskBridgeError(str(payload.get("error") or "Ошибка Яндекс Диска."))
    return payload


def _validate_connection(api_key: str, bridge_url: str) -> None:
    parsed = urlparse(bridge_url)
    if not api_key or not api_key.strip():
        raise ValueError("Не задан YANDEX_DISK_BRIDGE_API_KEY в секретах приложения.")
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("Адрес моста должен быть корректным HTTPS-адресом.")


def _post_bridge(data: dict[str, Any], *, api_key: str, bridge_url: str, timeout: int) -> dict[str, Any]:
    _validate_connection(api_key, bridge_url)
    request = urllib.request.Request(
        bridge_url, data=json.dumps(data, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-API-Key": api_key.strip()},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES)
            if response.status < 200 or response.status >= 300:
                raise YandexDiskBridgeError(f"Мост вернул HTTP {response.status}.")
    except urllib.error.HTTPError as exc:
        raise YandexDiskBridgeError(f"Мост вернул HTTP {exc.code}.") from exc
    except urllib.error.URLError as exc:
        raise YandexDiskBridgeError(f"Не удалось связаться с Яндекс Диском: {exc.reason}") from exc
    return _decode_bridge_response(raw)


def _extension(filename: str) -> str:
    name = filename.lower()
    return name[name.rfind("."):] if "." in name else ""


def _safe_relative_path(path: str) -> str:
    clean = (path or "").strip().strip("/")
    if not clean:
        return ""
    parts = clean.split("/")
    if any(part in {"", ".", ".."} or "\\" in part for part in parts):
        raise ValueError("Недопустимый путь внутри папки «Скрины».")
    return "/".join(parts)


def list_yandex_disk_files(*, api_key: str, bridge_url: str = DEFAULT_BRIDGE_URL,
                           path: str = "", offset: int = 0, limit: int = 100,
                           timeout: int = 30) -> dict[str, Any]:
    """List files and subfolders inside the configured Скрины root folder."""
    if offset < 0:
        raise ValueError("offset не может быть отрицательным.")
    if not 1 <= limit <= 1000:
        raise ValueError("limit должен быть от 1 до 1000.")
    relative_path = _safe_relative_path(path)
    payload = _post_bridge({"action": "list", "path": relative_path,
                            "offset": offset, "limit": limit},
                           api_key=api_key, bridge_url=bridge_url, timeout=timeout)
    if not isinstance(payload.get("files"), list):
        raise YandexDiskBridgeError("В ответе списка отсутствует массив files.")
    files = []
    for item in payload["files"]:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            continue
        name = item["name"]
        mime = str(item.get("type") or EXTENSION_MIME_TYPES.get(_extension(name), "application/octet-stream"))
        try:
            size = int(item.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        files.append({"name": name, "path": item.get("path") or "/".join(x for x in (relative_path, name) if x),
                      "size": size, "type": mime, "modified": item.get("modified"),
                      "supported": mime in ALLOWED_FILE_TYPES})
    folders = []
    for item in payload.get("folders", []):
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            folders.append({"name": item["name"],
                            "path": item.get("path") or "/".join(x for x in (relative_path, item["name"]) if x),
                            "modified": item.get("modified")})
    return {"folder": payload.get("folder", "Скрины"), "path": relative_path,
            "total": int(payload.get("total") or len(files) + len(folders)),
            "offset": int(payload.get("offset") or offset),
            "limit": int(payload.get("limit") or limit),
            "has_more": bool(payload.get("has_more")), "folders": folders, "files": files}


def _safe_filename(filename: str) -> str:
    clean = _safe_relative_path(filename)
    if not clean:
        raise ValueError("Укажите имя файла.")
    return clean


def _verify_image_signature(data: bytes, mime: str) -> None:
    signatures = {
        "image/png": data.startswith(bytes((137, 80, 78, 71, 13, 10, 26, 10))),
        "image/jpeg": data.startswith(bytes((255, 216, 255))),
        "image/webp": data[:4] == b"RIFF" and data[8:12] == b"WEBP",
        "image/gif": data.startswith((b"GIF87a", b"GIF89a")),
    }
    if mime in signatures and not signatures[mime]:
        raise YandexDiskBridgeError("Содержимое файла не соответствует заявленному формату.")


def get_file_from_yandex_disk(filename: str, *, api_key: str,
                              bridge_url: str = DEFAULT_BRIDGE_URL, timeout: int = 60,
                              max_file_bytes: int = MAX_FILE_BYTES) -> tuple[bytes, dict[str, Any]]:
    """Download a supported file; return bytes and metadata without importing it into image media."""
    clean = _safe_filename(filename)
    payload = _post_bridge({"action": "get", "filename": clean},
                           api_key=api_key, bridge_url=bridge_url, timeout=timeout)
    returned_name = str(payload.get("filename") or clean)
    mime = str(payload.get("content_type") or EXTENSION_MIME_TYPES.get(_extension(returned_name), "")).split(";", 1)[0].lower()
    if mime not in ALLOWED_FILE_TYPES:
        raise YandexDiskBridgeError(f"Тип файла не поддерживается: {mime or 'не определён'}.")
    try:
        declared_size = int(payload.get("size") or 0)
    except (TypeError, ValueError):
        declared_size = 0
    if declared_size > max_file_bytes:
        raise YandexDiskBridgeError(f"Файл превышает лимит {max_file_bytes // (1024 * 1024)} МБ.")

    if payload.get("inline") is True:
        encoded = payload.get("content_base64")
        if not isinstance(encoded, str) or not encoded:
            raise YandexDiskBridgeError("В ответе моста отсутствует content_base64.")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise YandexDiskBridgeError("Мост вернул повреждённые Base64-данные.") from exc
    else:
        download_url = _validated_yandex_download_url(payload.get("download_url") or "")
        try:
            with urllib.request.urlopen(download_url, timeout=timeout) as response:
                # urllib follows redirects; reject a redirect away from Yandex.
                final_url = response.geturl() if hasattr(response, "geturl") else download_url
                _validated_yandex_download_url(final_url)
                data = response.read(max_file_bytes + 1)
        except urllib.error.HTTPError as exc:
            raise YandexDiskBridgeError(f"Не удалось скачать файл: HTTP {exc.code}.") from exc
        except urllib.error.URLError as exc:
            raise YandexDiskBridgeError(f"Не удалось скачать файл: {exc.reason}") from exc
    if not data:
        raise YandexDiskBridgeError("Получен пустой файл.")
    if len(data) > max_file_bytes:
        raise YandexDiskBridgeError(f"Файл превышает лимит {max_file_bytes // (1024 * 1024)} МБ.")
    _verify_image_signature(data, mime)
    return data, {"filename": returned_name, "content_type": mime, "size": len(data),
                  "modified": payload.get("modified"), "source": "Яндекс Диск/Скрины"}


def get_image_from_yandex_disk(filename: str, *, api_key: str,
                               bridge_url: str = DEFAULT_BRIDGE_URL, timeout: int = 30) -> tuple[bytes, str, str]:
    """Backward-compatible wrapper for the existing image-only media library."""
    data, metadata = get_file_from_yandex_disk(filename, api_key=api_key,
                                                bridge_url=bridge_url, timeout=timeout)
    if metadata["content_type"] not in IMAGE_TYPES:
        raise YandexDiskBridgeError("В текущую графическую медиатеку можно импортировать только изображения.")
    return data, metadata["content_type"], metadata["filename"]


def import_yandex_disk_image(db_file: str, app_dir: str, filename: str, *,
                             api_key: str, bridge_url: str = DEFAULT_BRIDGE_URL) -> dict[str, Any]:
    """Save one downloaded image into the existing image-only media library."""
    from media_library import import_external_image_bytes
    data, metadata = get_file_from_yandex_disk(
        filename, api_key=api_key, bridge_url=bridge_url
    )
    if metadata["content_type"] not in IMAGE_TYPES:
        raise YandexDiskBridgeError(
            "В текущую графическую медиатеку можно импортировать только изображения."
        )
    return import_external_image_bytes(
        db_file, app_dir, data,
        original_name=metadata["filename"],
        mime_type=metadata["content_type"],
        provider="Яндекс Диск",
        remote_path=_safe_filename(filename),
        remote_modified=str(metadata.get("modified") or ""),
        remote_size=int(metadata.get("size") or len(data)),
    )
