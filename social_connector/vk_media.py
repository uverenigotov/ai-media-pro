"""VK media upload adapter.

Uploads media with a user-authorized VK API token, then returns an attachment
reference for a community wall post. Community-token wall posting remains a
separate operation in vk.py. Tokens and upload URLs are never returned or logged.
"""
from __future__ import annotations

import json
import mimetypes
import secrets
import uuid
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from social_connector.vk import DEFAULT_API_VERSION, VkAdapterError


def _api_call(
    method: str,
    params: dict[str, Any],
    *,
    token: str,
    api_version: str = DEFAULT_API_VERSION,
    opener: Callable[..., Any] | None = None,
) -> Any:
    if not token:
        raise VkAdapterError("Для загрузки медиа требуется отдельная авторизация VK с правами photos/video.")
    endpoint = f"https://api.vk.ru/method/{method}"

    def send(*, token_in_body: bool) -> dict[str, Any]:
        request_params = {**params, "v": api_version}
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if token_in_body:
            # VK API's documented request format accepts access_token as a
            # form parameter. Some VK ID-issued tokens are not accepted via
            # the generic Bearer header on media methods.
            request_params["access_token"] = token
        else:
            headers["Authorization"] = f"Bearer {token}"
        request = Request(
            endpoint,
            data=urlencode(request_params).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with (opener or urlopen)(request, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))
        if not isinstance(result, dict):
            raise VkAdapterError("VK вернул некорректный ответ при подготовке загрузки медиа.")
        return result

    try:
        payload = send(token_in_body=False)
        error = payload.get("error")
        # A code-5 response means the request was rejected before the method
        # ran, so retrying once with VK's form-parameter auth cannot duplicate
        # an upload or save operation.
        if isinstance(error, dict) and error.get("error_code") == 5:
            payload = send(token_in_body=True)
    except HTTPError as exc:
        if exc.code == 401:
            detail = "VK отклонил пользовательский токен для загрузки медиа (HTTP 401). Повторите авторизацию VK ID."
        elif exc.code == 403:
            detail = "VK запретил подготовку загрузки медиа (HTTP 403). Проверьте доступ пользовательского токена к photos/video."
        elif exc.code == 429:
            detail = "VK ограничил запросы загрузки медиа (HTTP 429). Повторите позже."
        elif exc.code >= 500:
            detail = f"Сервис VK для загрузки медиа временно недоступен (HTTP {exc.code})."
        else:
            detail = f"VK вернул HTTP {exc.code} при подготовке загрузки медиа."
        raise VkAdapterError(detail) from exc
    except (OSError, URLError, TimeoutError, ValueError) as exc:
        raise VkAdapterError("Не удалось выполнить запрос загрузки медиа в VK.") from exc

    if not isinstance(payload, dict):
        raise VkAdapterError("VK вернул некорректный ответ при подготовке загрузки медиа.")
    error = payload.get("error")
    if isinstance(error, dict):
        code = error.get("error_code")
        if code == 5:
            message = (
                "VK не принял пользовательский токен для API загрузки медиа "
                "(ошибка 5). Повторная авторизация тем же способом может не помочь."
            )
        elif code in {7, 15, 27, 1051}:
            message = (
                f"VK отклонил метод {method} (ошибка {code}). "
                "Это ответ VK API, а не подтверждение наличия или отсутствия запрошенных OAuth-прав. "
                "Проверьте доступ пользовательского токена к этому методу и ограничения приложения."
            )
        else:
            message = (
                f"VK не подтвердил подготовку загрузки медиа (ошибка {code}). "
                "Проверьте права и настройки приложения."
            )

        # Preserve VK's diagnostic subcode/message so method restrictions can
        # be distinguished from OAuth-scope issues. Never expose credentials.
        subcode = error.get("error_subcode")
        if subcode not in (None, ""):
            message += f" Подкод VK: {str(subcode)[:32]}."
        provider_message = str(error.get("error_msg") or "").strip()
        if provider_message:
            import re

            provider_message = re.sub(
                r"(?i)(access_token|refresh_token|client_secret|authorization)\s*[:=]\s*[^&\s,;]+",
                r"\1=[скрыто]",
                provider_message,
            )
            provider_message = re.sub(
                r"(?i)Bearer\s+\S+",
                "Bearer [скрыто]",
                provider_message,
            )
            provider_message = provider_message[:240]
            message += f" Сообщение VK: {provider_message}"
        raise VkAdapterError(message)
    if "response" not in payload:
        raise VkAdapterError("VK не вернул данные для загрузки медиа.")
    return payload["response"]


def _multipart_upload(
    upload_url: str,
    *,
    field_name: str,
    filename: str,
    media_bytes: bytes,
    mime_type: str,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    if not upload_url.startswith("https://"):
        raise VkAdapterError("VK вернул небезопасный адрес загрузки. Операция остановлена.")
    if not media_bytes:
        raise VkAdapterError("Нельзя загрузить пустой файл.")
    boundary = "----AIMediaPro" + uuid.uuid4().hex
    safe_name = filename.replace('"', "").replace("\r", "").replace("\n", "")[:180]
    parts = [
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="{field_name}"; filename="{safe_name}"\r\n'.encode(),
        f"Content-Type: {mime_type}\r\n\r\n".encode(),
        media_bytes,
        f"\r\n--{boundary}--\r\n".encode(),
    ]
    request = Request(
        upload_url,
        data=b"".join(parts),
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(sum(len(part) for part in parts)),
        },
        method="POST",
    )
    try:
        with (opener or urlopen)(request, timeout=180) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        if exc.code == 401:
            detail = "Сервер загрузки VK отклонил запрос (HTTP 401)."
        elif exc.code == 403:
            detail = "Сервер загрузки VK запретил передачу файла (HTTP 403). Проверьте доступ и ссылку загрузки."
        elif exc.code == 429:
            detail = "Сервер загрузки VK ограничил запросы (HTTP 429). Повторите позже."
        elif exc.code >= 500:
            detail = f"Сервер загрузки VK временно недоступен (HTTP {exc.code})."
        else:
            detail = f"Сервер загрузки VK вернул HTTP {exc.code}."
        raise VkAdapterError(detail) from exc
    except (OSError, URLError, TimeoutError, ValueError) as exc:
        raise VkAdapterError("VK не завершил загрузку файла. Проверьте соединение и статус медиа.") from exc
    if not isinstance(payload, dict) or payload.get("error"):
        raise VkAdapterError("Сервер загрузки VK отклонил файл.")
    return payload


def check_vk_wall_photo_upload_permission(
    *,
    group_id: str | int,
    user_token: str,
    api_version: str = DEFAULT_API_VERSION,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Check whether VK accepts this user token for wall-photo upload.

    This only requests an upload-server URL. It does not upload a file,
    save a photo, or publish a wall post. The returned URL is deliberately
    discarded and never exposed to the caller.
    """
    server = _api_call(
        "photos.getWallUploadServer",
        {"group_id": str(group_id)},
        token=user_token,
        api_version=api_version,
        opener=opener,
    )
    if not isinstance(server, dict) or not str(server.get("upload_url") or "").startswith("https://"):
        raise VkAdapterError(
            "VK принял запрос, но не вернул безопасный адрес сервера загрузки фотографии."
        )
    return {"ok": True, "method": "photos.getWallUploadServer"}


def upload_vk_wall_photo(
    *,
    group_id: str | int,
    filename: str,
    media_bytes: bytes,
    mime_type: str,
    user_token: str,
    api_version: str = DEFAULT_API_VERSION,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Upload one image to a community wall and return a VK attachment string."""
    if not mime_type.startswith("image/") or mime_type == "image/gif":
        raise VkAdapterError("Для стены VK поддерживаются статичные JPG, PNG и WEBP. GIF нужно преобразовать в статичное изображение.")
    server = _api_call(
        "photos.getWallUploadServer",
        {"group_id": str(group_id)},
        token=user_token,
        api_version=api_version,
        opener=opener,
    )
    upload_url = str(server.get("upload_url") or "") if isinstance(server, dict) else ""
    if not upload_url:
        raise VkAdapterError("VK не вернул адрес загрузки фотографии.")
    uploaded = _multipart_upload(
        upload_url,
        field_name="photo",
        filename=filename,
        media_bytes=media_bytes,
        mime_type=mime_type or mimetypes.guess_type(filename)[0] or "application/octet-stream",
        opener=opener,
    )
    if not uploaded.get("server") or not uploaded.get("photo") or not uploaded.get("hash"):
        raise VkAdapterError("VK вернул неполные данные загруженной фотографии.")
    saved = _api_call(
        "photos.saveWallPhoto",
        {
            "group_id": str(group_id),
            "server": uploaded["server"],
            "photo": uploaded["photo"],
            "hash": uploaded["hash"],
        },
        token=user_token,
        api_version=api_version,
        opener=opener,
    )
    photo = saved[0] if isinstance(saved, list) and saved else None
    if not isinstance(photo, dict) or not photo.get("id") or not photo.get("owner_id"):
        raise VkAdapterError("VK не вернул сохранённую фотографию для публикации.")
    attachment = f"photo{photo['owner_id']}_{photo['id']}"
    if photo.get("access_key"):
        attachment += f"_{photo['access_key']}"
    return {"attachment": attachment, "owner_id": str(photo["owner_id"]), "media_id": str(photo["id"])}


def upload_vk_wall_video(
    *,
    group_id: str | int,
    filename: str,
    media_bytes: bytes,
    mime_type: str,
    user_token: str,
    title: str = "",
    description: str = "",
    api_version: str = DEFAULT_API_VERSION,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Upload a video to a community and return a VK wall attachment string."""
    if mime_type not in {"video/mp4", "video/quicktime", "video/x-msvideo"}:
        raise VkAdapterError("Для VK используйте видео MP4, MOV или AVI.")
    saved = _api_call(
        "video.save",
        {
            "group_id": str(group_id),
            "name": str(title or filename)[:128],
            "description": str(description or "")[:5000],
            "wallpost": 0,
        },
        token=user_token,
        api_version=api_version,
        opener=opener,
    )
    upload_url = str(saved.get("upload_url") or "") if isinstance(saved, dict) else ""
    video_id = saved.get("video_id") if isinstance(saved, dict) else None
    owner_id = saved.get("owner_id") if isinstance(saved, dict) else None
    if not upload_url or not video_id or not owner_id:
        raise VkAdapterError("VK не вернул адрес загрузки или идентификатор видео.")
    _multipart_upload(
        upload_url,
        field_name="video_file",
        filename=filename,
        media_bytes=media_bytes,
        mime_type=mime_type,
        opener=opener,
    )
    attachment = f"video{owner_id}_{video_id}"
    if saved.get("access_key"):
        attachment += f"_{saved['access_key']}"
    return {"attachment": attachment, "owner_id": str(owner_id), "media_id": str(video_id)}
