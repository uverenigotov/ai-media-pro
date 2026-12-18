"""Safe direct uploads from AI MEDIA PRO media library to Yandex Disk."""
from __future__ import annotations

import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

from yandex_disk_bridge import (
    ALLOWED_FILE_TYPES,
    EXTENSION_MIME_TYPES,
    MAX_FILE_BYTES,
    YandexDiskBridgeError,
    _post_bridge,
    _safe_filename,
)

YANDEX_UPLOAD_HOST_SUFFIXES = (".yandex.net", ".yandex.ru")


def upload_file_to_yandex_disk(
    data: bytes,
    filename: str,
    *,
    content_type: str,
    api_key: str,
    bridge_url: str,
    overwrite: bool = False,
    timeout: int = 120,
    max_file_bytes: int = MAX_FILE_BYTES,
) -> dict[str, Any]:
    """Upload bytes using a short-lived Yandex Disk URL returned by upload_link.

    The API key is sent only to the bridge. It is never forwarded to the signed
    Yandex upload URL. Existing files are protected unless overwrite=True.
    """
    if not isinstance(data, bytes) or not data:
        raise ValueError("Файл пустой или передан в неверном формате.")
    if len(data) > max_file_bytes:
        raise ValueError(
            f"Файл превышает лимит {max_file_bytes // (1024 * 1024)} МБ."
        )

    relative_path = _safe_filename(filename)
    mime = str(content_type or "").split(";", 1)[0].strip().lower()
    basename = relative_path.rsplit("/", 1)[-1]
    extension = "." + basename.rsplit(".", 1)[-1].lower() if "." in basename else ""
    expected_mime = EXTENSION_MIME_TYPES.get(extension)
    if any(ord(char) < 32 for char in relative_path):
        raise ValueError("Имя файла содержит недопустимые управляющие символы.")
    if mime not in ALLOWED_FILE_TYPES:
        raise ValueError(f"Формат файла не поддерживается: {mime or 'не определён'}.")
    if not expected_mime or expected_mime != mime:
        raise ValueError("Расширение файла не соответствует поддерживаемому MIME-типу.")

    payload = _post_bridge(
        {
            "action": "upload_link",
            "path": relative_path,
            "content_type": mime,
            "overwrite": bool(overwrite),
        },
        api_key=api_key,
        bridge_url=bridge_url,
        timeout=30,
    )

    if payload.get("ok") is not True:
        raise YandexDiskBridgeError("Яндекс Диск не подтвердил подготовку загрузки.")
    if payload.get("method") != "PUT":
        raise YandexDiskBridgeError("Мост вернул неподдерживаемый метод загрузки.")
    returned_path = payload.get("path")
    # The deployed Bridge contract returns method + upload_url only. If a
    # future Bridge echoes the path, still verify it rather than trusting it.
    if returned_path not in (None, relative_path):
        raise YandexDiskBridgeError("Путь в ответе моста не совпадает с запрошенным.")

    upload_url = payload.get("upload_url")
    parsed = urlparse(upload_url or "")
    host = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:
        port = -1
    if (
        parsed.scheme != "https"
        or not host
        or not any(host.endswith(suffix) for suffix in YANDEX_UPLOAD_HOST_SUFFIXES)
        or parsed.username
        or parsed.password
        or parsed.fragment
        or port not in (None, 443)
    ):
        raise YandexDiskBridgeError(
            "Мост не вернул безопасную временную ссылку загрузки Яндекс Диска."
        )

    request = urllib.request.Request(
        upload_url,
        data=data,
        headers={"Content-Type": mime},
        method="PUT",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            final_url = response.geturl() if hasattr(response, "geturl") else upload_url
            final = urlparse(final_url or "")
            final_host = (final.hostname or "").lower()
            try:
                final_port = final.port
            except ValueError:
                final_port = -1
            if (
                final.scheme != "https"
                or not any(final_host.endswith(suffix) for suffix in YANDEX_UPLOAD_HOST_SUFFIXES)
                or final.username
                or final.password
                or final.fragment
                or final_port not in (None, 443)
            ):
                raise YandexDiskBridgeError("Сервер загрузки перенаправил запрос на небезопасный адрес.")
            status = int(response.status)
    except urllib.error.HTTPError as exc:
        if exc.code == 409 and not overwrite:
            raise YandexDiskBridgeError(
                "Файл с таким именем уже существует. Выберите другое имя "
                "или отдельно разрешите перезапись."
            ) from exc
        if exc.code in (401, 403):
            raise YandexDiskBridgeError(
                "Временная ссылка загрузки недействительна или истекла. Повторите загрузку."
            ) from exc
        raise YandexDiskBridgeError(
            f"Яндекс Диск отклонил загрузку (HTTP {exc.code})."
        ) from exc
    except urllib.error.URLError as exc:
        raise YandexDiskBridgeError(
            f"Не удалось передать файл на Яндекс Диск: {exc.reason}"
        ) from exc

    if status not in (200, 201, 202):
        raise YandexDiskBridgeError(
            f"Яндекс Диск вернул неожиданный статус загрузки: HTTP {status}."
        )

    return {
        "ok": True,
        "action": "upload_link",
        "path": relative_path,
        "size": len(data),
        "content_type": mime,
        "upload_status": status,
        "overwrite": bool(overwrite),
    }
