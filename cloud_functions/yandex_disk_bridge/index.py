"""Yandex Cloud Function source for the AI MEDIA PRO Yandex Disk Bridge.

Configure YANDEX_DISK_TOKEN and BRIDGE_API_KEY as environment variables.
Never commit real credentials. The bridge lists, downloads, and issues signed
upload links for files inside disk:/Скрины.
"""
import os
import json
import base64
import hmac
import urllib.parse
import urllib.request
import urllib.error
import re
import uuid

YANDEX_API = "https://cloud-api.yandex.net/v1/disk/resources"
FOLDER = "disk:/Скрины"
ALLOWED_ORIGIN = "https://uverenigotov.github.io"
MAX_INLINE_SIZE = 3 * 1024 * 1024
MAX_FILE_SIZE = 500 * 1024 * 1024
REQUEST_TIMEOUT = 15

EXTENSION_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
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
ALLOWED_TYPES = set(EXTENSION_TYPES.values()) | {"text/xml"}

UPLOAD_TYPES = {
    "image/jpeg", "image/png", "image/webp", "image/gif",
    "video/mp4", "video/quicktime", "video/x-msvideo",
}


def json_response(status, data):
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json; charset=utf-8",
            "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
            "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, X-API-Key",
            "Access-Control-Max-Age": "86400",
            "Vary": "Origin",
        },
        "body": json.dumps(data, ensure_ascii=False),
    }


def normalize_event(event):
    if isinstance(event, dict):
        return event
    if isinstance(event, str):
        try:
            parsed = json.loads(event)
            if isinstance(parsed, dict):
                return parsed
        except (ValueError, TypeError):
            pass
    return {}


def get_request_method(event):
    method = event.get("httpMethod")
    if not method:
        context = event.get("requestContext") or {}
        method = ((context.get("http") or {}).get("method"))
    return str(method or "").upper()


def get_request_data(event):
    body = event.get("body")
    if event.get("isBase64Encoded") and isinstance(body, str):
        try:
            body = base64.b64decode(body).decode("utf-8")
        except Exception:
            return {}
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except (ValueError, TypeError):
            return {}
    if isinstance(body, dict):
        return body
    # Keep direct invocation tests compatible with the deployed function.
    allowed_keys = {
        "action", "path", "filename", "content_type", "api_key",
        "offset", "limit", "overwrite",
    }
    return {key: event[key] for key in allowed_keys if key in event}


def get_header(event, name):
    for key, value in (event.get("headers") or {}).items():
        if str(key).lower() == name.lower():
            return value
    return None


def disk_request(url, token):
    request = urllib.request.Request(
        url,
        headers={"Authorization": "OAuth " + token, "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
        return response.read()


def get_download_link(path, token):
    params = urllib.parse.urlencode({"path": path})
    result = json.loads(disk_request(YANDEX_API + "/download?" + params, token))
    return result.get("href")


def get_upload_link(path, token, overwrite=False):
    params = urllib.parse.urlencode({
        "path": path,
        "overwrite": "true" if overwrite else "false",
    })
    return json.loads(disk_request(YANDEX_API + "/upload?" + params, token))


def safe_yandex_href(value):
    parsed = urllib.parse.urlsplit(str(value or ""))
    host = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:
        port = -1
    return (
        parsed.scheme == "https"
        and host.endswith((".yandex.ru", ".yandex.net"))
        and not parsed.username
        and not parsed.password
        and not parsed.fragment
        and port in (None, 443)
    )


def get_file_metadata(path, token):
    params = urllib.parse.urlencode({"path": path})
    metadata = json.loads(disk_request(YANDEX_API + "?" + params, token))
    if metadata.get("type") != "file":
        return None, None, None
    filename = path.rsplit("/", 1)[-1]
    mime = (
        metadata.get("mime_type")
        or EXTENSION_TYPES.get(os.path.splitext(filename)[1].lower(), "")
    ).lower()
    return metadata, mime, int(metadata.get("size") or 0)


def parse_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "да")
    return bool(value)


def handle_download_link(data, token):
    relative_path = safe_relative_path(data.get("filename") or data.get("path"))
    if not relative_path:
        return json_response(400, {"ok": False, "error": "Недопустимый путь файла"})
    path = FOLDER + "/" + relative_path
    metadata, mime, size = get_file_metadata(path, token)
    if metadata is None:
        return json_response(400, {"ok": False, "error": "Это не файл"})
    if mime not in ALLOWED_TYPES:
        return json_response(415, {"ok": False, "error": "Формат файла не поддерживается"})
    if size < 1 or size > MAX_FILE_SIZE:
        return json_response(413, {"ok": False, "error": "Размер файла вне допустимого диапазона"})
    download_url = get_download_link(path, token)
    if not safe_yandex_href(download_url):
        return json_response(502, {"ok": False, "error": "Не получена безопасная ссылка скачивания"})
    return json_response(200, {
        "ok": True,
        "filename": relative_path.rsplit("/", 1)[-1],
        "content_type": mime,
        "size": size,
        "modified": metadata.get("modified"),
        "inline": False,
        "download_url": download_url,
    })


def handle_upload_link(data, token):
    relative_path = safe_relative_path(data.get("path"))
    if not relative_path:
        return json_response(400, {"ok": False, "error": "Недопустимый путь файла"})
    mime = str(data.get("content_type") or "").lower()
    extension = os.path.splitext(relative_path)[1].lower()
    if mime not in UPLOAD_TYPES:
        return json_response(415, {"ok": False, "error": "Формат загрузки не поддерживается"})
    if EXTENSION_TYPES.get(extension) != mime:
        return json_response(400, {"ok": False, "error": "Расширение файла не совпадает с MIME-типом"})
    path = FOLDER + "/" + relative_path
    link = get_upload_link(path, token, overwrite=parse_bool(data.get("overwrite", False)))
    upload_url = str(link.get("href") or "")
    if not safe_yandex_href(upload_url):
        return json_response(502, {"ok": False, "error": "Яндекс Диск не вернул безопасную ссылку загрузки"})
    return json_response(200, {
        "ok": True,
        "method": str(link.get("method") or "PUT").upper(),
        "upload_url": upload_url,
    })


def safe_relative_path(value):
    if not isinstance(value, str):
        return None
    clean = value.strip().strip("/")
    # The Bridge owns FOLDER ("disk:/Скрины"). Accept either the relative
    # paths returned by list(), or a full URI for that exact folder. Strip
    # only our configured folder prefix; never reinterpret another Disk path.
    folder_uri_prefix = FOLDER.rstrip("/") + "/"
    if clean.startswith(folder_uri_prefix):
        clean = clean[len(folder_uri_prefix):]
    if not clean:
        return ""
    parts = clean.split("/")
    if any(part in ("", ".", "..") or "\\" in part for part in parts):
        return None
    # Reject other absolute Disk URIs and folder-qualified paths. The API
    # contract after normalization is always relative to FOLDER.
    if parts[0].lower().startswith("disk:") or parts[0] == "Скрины":
        return None
    return "/".join(parts)


def _safe_upstream_error(error):
    """Extract only short, non-secret Yandex error fields; never log raw bodies."""
    try:
        raw = error.read(8192).decode("utf-8", errors="replace")
        payload = json.loads(raw)
    except Exception:
        return ""
    if not isinstance(payload, dict):
        return ""
    parts = []
    for key in ("error", "message", "description"):
        value = payload.get(key)
        if value is None:
            continue
        text = str(value).strip()
        text = re.sub(r"https?://\S+", "[URL скрыт]", text)
        text = re.sub(r"(?i)\b(?:oauth|bearer)\s+\S+", "[секрет скрыт]", text)
        text = re.sub(r"(?i)(access_token|refresh_token|token|key)=([^&\s]+)", r"\1=[секрет скрыт]", text)
        if text and text not in parts:
            parts.append(text[:240])
    return "; ".join(parts)[:500]


def _log_bridge_failure(diagnostic_id, request_id, stage, action, error_type,
                        upstream_status=None, upstream_error=""):
    # Deliberately omit request bodies, paths, headers, tokens and signed URLs.
    record = {
        "event": "yandex_disk_bridge_error",
        "diagnostic_id": diagnostic_id,
        "request_id": request_id,
        "stage": stage,
        "action": action,
        "exception_type": error_type,
        "upstream_status": upstream_status,
        "upstream_error": upstream_error or None,
    }
    print(json.dumps(record, ensure_ascii=False))


def handler(event, context):
    event = normalize_event(event)
    method = get_request_method(event)
    if method == "OPTIONS":
        return {"statusCode": 204, "headers": {
            "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
            "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, X-API-Key",
            "Access-Control-Max-Age": "86400", "Vary": "Origin",
        }, "body": ""}
    if method and method != "POST":
        return json_response(405, {"ok": False, "error": "Разрешён только POST"})

    diagnostic_id = uuid.uuid4().hex[:12]
    request_id = getattr(context, "request_id", None) or (
        (event.get("requestContext") or {}).get("requestId")
        if isinstance(event, dict) else None
    )
    action = "unknown"
    stage = "request_validation"
    try:
        token = os.environ.get("YANDEX_DISK_TOKEN")
        api_key = os.environ.get("BRIDGE_API_KEY")
        if not token or not api_key:
            return json_response(500, {"ok": False, "error": "Не настроены переменные окружения"})

        data = get_request_data(event)
        supplied_key = get_header(event, "X-API-Key") or data.get("api_key") or event.get("api_key")
        if not supplied_key or not hmac.compare_digest(
            str(supplied_key).encode("utf-8"), api_key.encode("utf-8")
        ):
            return json_response(403, {"ok": False, "error": "Доступ запрещён"})

        action = data.get("action", "list")
        if action == "list":
            stage = "list"
            try:
                offset = max(0, int(data.get("offset", 0)))
                limit = max(1, min(int(data.get("limit", 100)), 1000))
            except (TypeError, ValueError):
                return json_response(400, {"ok": False, "error": "Неверные offset или limit"})
            relative_path = safe_relative_path(data.get("path", ""))
            if relative_path is None:
                return json_response(400, {"ok": False, "error": "Недопустимый путь папки"})
            disk_path = FOLDER + ("/" + relative_path if relative_path else "")
            params = urllib.parse.urlencode({"path": disk_path, "limit": limit, "offset": offset})
            result = json.loads(disk_request(YANDEX_API + "?" + params, token))
            embedded = result.get("_embedded", {})
            items = embedded.get("items", [])
            total = int(embedded.get("total", len(items)))
            files, folders = [], []
            for item in items:
                name = item.get("name") or ""
                if item.get("type") == "dir":
                    folders.append({"name": name, "path": "/".join(x for x in (relative_path, name) if x),
                                    "modified": item.get("modified")})
                elif item.get("type") == "file":
                    mime = (item.get("mime_type") or EXTENSION_TYPES.get(
                        os.path.splitext(name)[1].lower(), "application/octet-stream"
                    )).lower()
                    files.append({
                        "name": name, "path": "/".join(x for x in (relative_path, name) if x),
                        "size": item.get("size", 0), "type": mime,
                        "modified": item.get("modified"),
                    })
            return json_response(200, {
                "ok": True, "folder": "Скрины", "path": relative_path,
                "total": total, "offset": offset, "limit": limit,
                "has_more": offset + len(items) < total,
                "folders": folders, "files": files,
            })

        if action == "download_link":
            stage = "download_link"
            return handle_download_link(data, token)

        if action == "upload_link":
            stage = "upload_link"
            return handle_upload_link(data, token)

        if action == "get":
            stage = "get_metadata"
            filename = data.get("filename") or data.get("path")
            relative_path = safe_relative_path(filename)
            if not relative_path:
                return json_response(400, {"ok": False, "error": "Недопустимый путь файла"})
            path = FOLDER + "/" + relative_path
            filename = relative_path.rsplit("/", 1)[-1]
            params = urllib.parse.urlencode({"path": path})
            metadata = json.loads(disk_request(YANDEX_API + "?" + params, token))
            if metadata.get("type") != "file":
                return json_response(400, {"ok": False, "error": "Это не файл"})
            mime = (metadata.get("mime_type") or EXTENSION_TYPES.get(
                os.path.splitext(filename)[1].lower(), ""
            )).lower()
            if mime not in ALLOWED_TYPES:
                return json_response(415, {"ok": False, "error": "Формат файла не поддерживается"})
            size = int(metadata.get("size") or 0)
            if size > MAX_FILE_SIZE:
                return json_response(413, {"ok": False, "error": "Файл превышает лимит 500 МБ"})
            stage = "get_download_link"
            download_url = get_download_link(path, token)
            if not download_url:
                return json_response(502, {"ok": False, "error": "Не получена ссылка скачивания"})
            common = {
                "ok": True, "filename": filename, "content_type": mime,
                "size": size, "modified": metadata.get("modified"),
            }
            if size > MAX_INLINE_SIZE:
                common.update({"inline": False, "download_url": download_url})
                return json_response(200, common)
            stage = "download_content"
            request = urllib.request.Request(download_url)
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                file_data = response.read(MAX_INLINE_SIZE + 1)
            if len(file_data) > MAX_INLINE_SIZE:
                common.update({"inline": False, "download_url": download_url})
                return json_response(200, common)
            common.update({
                "size": len(file_data), "inline": True,
                "content_base64": base64.b64encode(file_data).decode("ascii"),
            })
            return json_response(200, common)

        return json_response(400, {"ok": False, "error": "Неизвестное действие"})
    except urllib.error.HTTPError as error:
        upstream_error = _safe_upstream_error(error)
        _log_bridge_failure(
            diagnostic_id, request_id, stage, str(action), type(error).__name__,
            upstream_status=error.code, upstream_error=upstream_error,
        )
        return json_response(502, {
            "ok": False,
            "error": "Ошибка Яндекс Диска",
            "upstream_status": error.code,
            "upstream_error": upstream_error or None,
            "diagnostic_id": diagnostic_id,
            "stage": stage,
        })
    except Exception as error:
        _log_bridge_failure(
            diagnostic_id, request_id, stage, str(action), type(error).__name__,
        )
        return json_response(500, {
            "ok": False,
            "error": "Внутренняя ошибка моста",
            "diagnostic_id": diagnostic_id,
            "stage": stage,
        })
