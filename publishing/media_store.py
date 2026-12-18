"""Private media storage for publishing.

The configured root must be a persistent private volume in production. This
module never makes uploaded files public or sends them to a social platform.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import mimetypes
import os
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Iterator
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

ALLOWED = {
    ".mp4": ("video/mp4",),
    ".mov": ("video/quicktime",),
    ".avi": ("video/x-msvideo",),
    ".jpg": ("image/jpeg",),
    ".jpeg": ("image/jpeg",),
    ".png": ("image/png",),
    ".webp": ("image/webp",),
    ".gif": ("image/gif",),
}
DEFAULT_MAX_BYTES = 500 * 1024 * 1024


def _sniff(data: bytes, extension: str) -> str:
    if extension in (".mp4", ".mov") and len(data) >= 12 and data[4:8] == b"ftyp":
        return "video/mp4" if extension == ".mp4" else "video/quicktime"
    if extension == ".avi" and len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"AVI ":
        return "video/x-msvideo"
    if extension in (".jpg", ".jpeg") and data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if extension == ".png" and data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if extension == ".webp" and len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if extension == ".gif" and data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    raise ValueError("Формат файла не прошёл проверку сигнатуры.")


def _save_local_upload(upload: BinaryIO, original_name: str, root: str | Path,
                max_bytes: int | None = None) -> dict[str, object]:
    extension = Path(original_name).suffix.lower()
    if extension not in ALLOWED:
        raise ValueError("Разрешены MP4, MOV, AVI, JPG, PNG, WEBP и GIF.")
    limit = max_bytes if max_bytes is not None else int(os.getenv("PUBLISHING_MAX_UPLOAD_BYTES", DEFAULT_MAX_BYTES))
    if limit < 1:
        raise ValueError("Лимит загрузки должен быть положительным.")
    data = upload.read(limit + 1)
    if not data:
        raise ValueError("Файл пуст.")
    if len(data) > limit:
        raise ValueError(f"Файл превышает лимит {limit // (1024 * 1024)} МБ.")
    mime_type = _sniff(data, extension)
    digest = hashlib.sha256(data).hexdigest()
    directory = Path(root).expanduser()
    directory.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{extension}"
    destination = directory / stored_name
    temporary = directory / f".{stored_name}.uploading"
    try:
        with temporary.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    finally:
        if temporary.exists():
            temporary.unlink()
    return {
        "media_key": uuid.uuid4().hex,
        "original_name": Path(original_name).name[:255],
        "stored_name": stored_name,
        "mime_type": mime_type,
        "size_bytes": len(data),
        "sha256": digest,
        "path": str(destination),
        "storage_provider": "local",
    }


def resolve_media_path(root: str | Path, stored_name: str) -> Path:
    """Resolve a database filename safely inside the configured media root."""
    if not stored_name or Path(stored_name).name != stored_name:
        raise ValueError("Некорректное имя сохранённого файла.")
    directory = Path(root).expanduser().resolve()
    candidate = (directory / stored_name).resolve()
    if candidate.parent != directory:
        raise ValueError("Путь к медиа выходит за пределы хранилища.")
    if not candidate.is_file():
        raise FileNotFoundError("Файл медиа отсутствует в хранилище.")
    return candidate


# --- AI MEDIA PRO Storage Adapter -----------------------------------------
# The adapter lives inside the existing media_store module. It talks to the
# already deployed Yandex Disk Bridge; it never changes or deploys that Bridge.

DEFAULT_BRIDGE_URL = "https://functions.yandexcloud.net/d4e2o08spvmfn60pl3dg"
REMOTE_PREFIX = "yandex_disk:"
CHUNK_SIZE = 1024 * 1024


class StorageAdapterError(ValueError):
    """Safe storage error suitable for display in the Publishing UI."""


class BridgeRequestError(StorageAdapterError):
    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        upstream_status: int | None = None,
        diagnostic_id: str | None = None,
        stage: str | None = None,
        upstream_error: str | None = None,
    ):
        super().__init__(message)
        self.http_status = http_status
        self.upstream_status = upstream_status
        self.diagnostic_id = diagnostic_id
        self.stage = stage
        self.upstream_error = upstream_error


class UploadConfirmationTimeout(StorageAdapterError):
    """The full request body was sent, but Yandex did not return its PUT response."""

    def __init__(self, sent: int, size: int):
        self.sent = sent
        self.size = size
        super().__init__(
            f"Яндекс Диск не подтвердил ответ на загрузку: передано {sent}/{size} байт."
        )


def _validated_yandex_signed_url(url: str, purpose: str) -> Any:
    """Accept only HTTPS signed URLs issued on a Yandex-owned host."""
    parsed = urlsplit(str(url or ""))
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
        raise StorageAdapterError(
            f"Bridge вернул небезопасную временную ссылку {purpose}. Операция остановлена."
        )
    return parsed


def _secret_value(name: str, default: str = "") -> str:
    """Read Streamlit Cloud Secrets first; use environment variables as fallback.

    Streamlit deployments may also expose an older environment value. Giving
    the app's explicitly configured Secrets precedence prevents a stale
    environment setting (for example, provider=local) from silently overriding
    the Publishing configuration.
    """
    try:
        import streamlit as st

        value = st.secrets.get(name)
        if value is not None:
            value = str(value).strip()
            if value:
                return value
    except Exception:
        # Outside Streamlit, or when no secrets.toml is configured, fall back
        # to environment variables for local development and deployment.
        pass

    value = os.getenv(name, "").strip()
    return value if value else default


def get_storage_provider() -> str:
    provider = _secret_value("PUBLISHING_STORAGE_PROVIDER", "local").lower()
    if provider not in {"local", "yandex_disk"}:
        raise StorageAdapterError(
            "Неизвестный PUBLISHING_STORAGE_PROVIDER. Допустимы local и yandex_disk."
        )
    return provider


def _bridge_config() -> tuple[str, str]:
    endpoint = _secret_value("PUBLISHING_YANDEX_BRIDGE_URL", DEFAULT_BRIDGE_URL)
    api_key = _secret_value("PUBLISHING_YANDEX_BRIDGE_API_KEY")
    if not endpoint or not api_key:
        raise StorageAdapterError(
            "Yandex Disk Bridge не настроен: добавьте "
            "PUBLISHING_YANDEX_BRIDGE_API_KEY в Secrets Publishing. "
            "Сам ключ не нужно помещать в чат или GitHub."
        )
    parsed = urlsplit(endpoint)
    if parsed.scheme != "https" or not parsed.netloc:
        raise StorageAdapterError("Для Yandex Disk Bridge требуется корректный HTTPS URL.")
    return endpoint, api_key


def is_yandex_bridge_configured() -> bool:
    try:
        _bridge_config()
        return True
    except StorageAdapterError:
        return False


def _bridge_request(payload: dict[str, Any], *, opener=None) -> dict[str, Any]:
    endpoint, api_key = _bridge_config()
    request = Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-API-Key": api_key},
        method="POST",
    )
    try:
        with (opener or urlopen)(request, timeout=60) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        try:
            error_data = json.loads(exc.read().decode("utf-8"))
        except Exception:
            error_data = {}
        if not isinstance(error_data, dict):
            error_data = {}
        upstream_status = error_data.get("upstream_status", error_data.get("status"))
        upstream_error = str(error_data.get("upstream_error") or "").strip()[:500] or None
        diagnostic_id = str(error_data.get("diagnostic_id") or "").strip()[:64] or None
        stage = str(error_data.get("stage") or "").strip()[:64] or None
        if exc.code in {401, 403}:
            message = "Yandex Disk Bridge не подтвердил ключ доступа. Проверьте Secret Publishing."
        else:
            details = ["Yandex Disk Bridge отклонил запрос."]
            if stage:
                details.append(f"Этап: {stage}.")
            if str(upstream_status).isdigit():
                details.append(f"Код Яндекс Диска: {int(upstream_status)}.")
            if upstream_error:
                details.append(f"Ответ Яндекс Диска: {upstream_error}.")
            if diagnostic_id:
                details.append(f"ID диагностики: {diagnostic_id}.")
            message = " ".join(details)
        raise BridgeRequestError(
            message,
            http_status=exc.code,
            upstream_status=int(upstream_status) if str(upstream_status).isdigit() else None,
            diagnostic_id=diagnostic_id,
            stage=stage,
            upstream_error=upstream_error,
        ) from exc
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        raise BridgeRequestError(
            "Не удалось связаться с Yandex Disk Bridge. Проверьте доступность сервиса."
        ) from exc
    if not isinstance(result, dict):
        raise BridgeRequestError("Yandex Disk Bridge вернул некорректный ответ.")
    if result.get("ok") is not True:
        stage = str(result.get("stage") or "").strip()[:64] or None
        diagnostic_id = str(result.get("diagnostic_id") or "").strip()[:64] or None
        upstream_status = result.get("upstream_status", result.get("status"))
        upstream_error = str(result.get("upstream_error") or "").strip()[:500] or None
        details = [str(result.get("error") or "Yandex Disk Bridge отклонил запрос.")[:240]]
        if stage:
            details.append(f"Этап: {stage}.")
        if str(upstream_status).isdigit():
            details.append(f"Код Яндекс Диска: {int(upstream_status)}.")
        if upstream_error:
            details.append(f"Ответ Яндекс Диска: {upstream_error}.")
        if diagnostic_id:
            details.append(f"ID диагностики: {diagnostic_id}.")
        raise BridgeRequestError(
            " ".join(details),
            http_status=None,
            upstream_status=int(upstream_status) if str(upstream_status).isdigit() else None,
            diagnostic_id=diagnostic_id,
            stage=stage,
            upstream_error=upstream_error,
        )
    return result


def _put_signed_url(upload_url: str, source: BinaryIO, size: int, mime_type: str) -> int:
    """Stream bytes directly to Yandex Disk; never send the Bridge API key here."""
    parsed = _validated_yandex_signed_url(upload_url, "загрузки")
    connection = http.client.HTTPSConnection(parsed.hostname, parsed.port or 443, timeout=120)
    target = parsed.path or "/"
    if parsed.query:
        target += "?" + parsed.query
    sent = 0
    try:
        connection.putrequest("PUT", target)
        connection.putheader("Content-Type", mime_type)
        connection.putheader("Content-Length", str(size))
        connection.endheaders()
        source.seek(0)
        while True:
            chunk = source.read(CHUNK_SIZE)
            if not chunk:
                break
            connection.send(chunk)
            sent += len(chunk)
        if sent != size:
            raise StorageAdapterError("Поток файла изменился во время загрузки.")
        try:
            response = connection.getresponse()
            status = int(response.status)
            response.read(1024)
        except (OSError, TimeoutError, http.client.HTTPException) as exc:
            # The full body was sent, but the acknowledgement may have been lost.
            # Verify the deterministic remote path and full checksum before failing.
            if sent == size:
                raise UploadConfirmationTimeout(sent, size) from exc
            raise
        if status not in {200, 201, 202}:
            raise StorageAdapterError(
                f"Яндекс Диск не подтвердил загрузку файла (HTTP {status})."
            )
        return status
    except StorageAdapterError:
        raise
    except (OSError, TimeoutError, http.client.HTTPException) as exc:
        # Expose only safe diagnostics: exception class, errno and byte progress.
        # Never include the signed upload URL, its query string, or credentials.
        detail = type(exc).__name__
        error_number = getattr(exc, "errno", None)
        diagnostic = f"{detail}; передано {sent}/{size} байт"
        if error_number is not None:
            diagnostic += f"; errno={error_number}"
        raise StorageAdapterError(
            f"Прямая загрузка на Яндекс Диск прервалась. Диагностика: {diagnostic}."
        ) from exc
    finally:
        connection.close()


def _prepare_upload(upload: BinaryIO, limit: int):
    if hasattr(upload, "seek"):
        try:
            upload.seek(0)
        except (OSError, ValueError):
            pass
    spool = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
    digest = hashlib.sha256()
    prefix = b""
    size = 0
    try:
        while True:
            chunk = upload.read(CHUNK_SIZE)
            if not chunk:
                break
            if not isinstance(chunk, (bytes, bytearray)):
                raise StorageAdapterError("Поток загрузки вернул некорректные данные.")
            size += len(chunk)
            if size > limit:
                raise StorageAdapterError(f"Файл превышает лимит {limit // (1024 * 1024)} МБ.")
            if len(prefix) < 64:
                prefix += bytes(chunk[:64 - len(prefix)])
            digest.update(chunk)
            spool.write(chunk)
        if size == 0:
            raise StorageAdapterError("Файл пуст.")
        spool.seek(0)
        return spool, size, digest.hexdigest(), prefix
    except Exception:
        spool.close()
        raise


class YandexDiskBridge:
    """Client for the existing Bridge API: list, get and upload_link + direct PUT."""

    def check_connection(self) -> dict[str, Any]:
        """Run non-destructive Bridge preflight checks; never upload file bytes."""
        result = _bridge_request({"action": "list", "path": "", "limit": 100, "offset": 0})
        files = result.get("files") if isinstance(result.get("files"), list) else []
        supported = {
            "image/jpeg", "image/png", "image/webp", "image/gif",
            "video/mp4", "video/quicktime", "video/x-msvideo",
        }
        candidate = None
        for item in files:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            mime = str(item.get("type") or item.get("mime_type") or "").lower()
            if not mime:
                mime = mimetypes.guess_type(name)[0] or ""
            if mime in supported and str(item.get("path") or name).strip():
                candidate = item
                break

        download_link_checked = False
        if candidate is not None:
            candidate_path = str(candidate.get("path") or candidate.get("name"))
            download = _bridge_request({"action": "download_link", "path": candidate_path})
            _validated_yandex_signed_url(str(download.get("download_url") or ""), "скачивания")
            download_link_checked = True

        # Yandex returns a signed upload URL before any bytes are PUT. This
        # checks upload authorization without creating a file in the user's Disk.
        probe_path = f"publishing_healthcheck_{uuid.uuid4().hex}.png"
        upload = _bridge_request({
            "action": "upload_link",
            "path": probe_path,
            "content_type": "image/png",
            "overwrite": False,
        })
        if str(upload.get("method") or "").upper() != "PUT":
            raise StorageAdapterError("Bridge не подтвердил метод PUT для загрузки.")
        _validated_yandex_signed_url(str(upload.get("upload_url") or ""), "загрузки")

        return {
            "ok": True,
            "provider": "yandex_disk",
            "folder": result.get("folder", "Скрины"),
            "total": int(result.get("total", len(files))),
            "files_count": len(files),
            "folders_count": len(result.get("folders") or []),
            "list_checked": True,
            "download_link_checked": download_link_checked,
            "upload_link_checked": True,
            "upload_bytes_sent": False,
        }

    def list_files(self, path: str = "", *, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        if limit < 1 or limit > 1000 or offset < 0:
            raise StorageAdapterError("Параметры списка файлов вне допустимого диапазона.")
        return _bridge_request({"action": "list", "path": path, "limit": limit, "offset": offset})

    def get_file_info(self, path: str) -> dict[str, Any]:
        path = self._safe_remote_path(path)
        # Keep the deployed Bridge's established "get" contract. It returns
        # metadata plus either inline bytes or a signed URL, depending on size.
        result = _bridge_request({"action": "get", "path": path})
        return {
            "provider": "yandex_disk",
            "path": path,
            "filename": result.get("filename"),
            "content_type": result.get("content_type"),
            "size": int(result.get("size", 0)),
            "modified": result.get("modified"),
        }

    @staticmethod
    def _safe_remote_path(path: str) -> str:
        clean = str(path or "").strip().strip("/")
        # Normalize a full URI for the Bridge's configured folder. Stored
        # media paths and API requests remain relative to "Скрины".
        # Accept the two path shapes that can be emitted by older list
        # responses or copied from the Yandex Disk UI, but always store and
        # send a path relative to the Bridge's configured "Скрины" folder.
        for folder_prefix in ("disk:/Скрины/", "Скрины/"):
            if clean.startswith(folder_prefix):
                clean = clean[len(folder_prefix):]
                break
        parts = PurePosixPath(clean).parts
        if (
            not clean
            or not parts
            or any(part in {"", ".", ".."} or "\\" in part for part in parts)
            or parts[0].lower().startswith("disk:")
            or parts[0] == "Скрины"
        ):
            raise StorageAdapterError("Некорректный путь удалённого медиа.")
        return "/".join(parts)

    def get_temporary_download_url(self, path: str) -> str:
        """Return a short-lived, signed Yandex download URL without publishing the file."""
        path = self._safe_remote_path(path)
        # The deployed Bridge explicitly supports download_link for files of
        # every size. Do not mask auth/network/provider errors with a fallback
        # to get(), which may return Base64 and hide the original failure.
        result = _bridge_request({"action": "download_link", "path": path})
        if result.get("inline") is True or result.get("content_base64"):
            raise StorageAdapterError(
                "Bridge вернул содержимое файла вместо временной ссылки. "
                "Для Metricool требуется прямая HTTPS-ссылка."
            )
        download_url = str(result.get("download_url") or "")
        _validated_yandex_signed_url(download_url, "скачивания")
        return download_url

    def upload_stream(
        self,
        upload: BinaryIO,
        original_name: str,
        max_bytes: int | None = None,
    ) -> dict[str, object]:
        filename = Path(original_name).name.replace("\\", "_").replace("/", "_")[:255]
        extension = Path(filename).suffix.lower()
        if extension not in ALLOWED:
            raise StorageAdapterError("Разрешены MP4, MOV, AVI, JPG, PNG, WEBP и GIF.")
        limit = max_bytes if max_bytes is not None else int(
            _secret_value("PUBLISHING_MAX_UPLOAD_BYTES", str(DEFAULT_MAX_BYTES))
        )
        limit = min(max(int(limit), 1), DEFAULT_MAX_BYTES)
        spool, size, digest, prefix = _prepare_upload(upload, limit)
        try:
            mime_type = _sniff(prefix, extension)
            # Canonical MIME extensions make .jpg/.jpeg copies share one remote key.
            canonical_extension = {
                "image/jpeg": ".jpg",
                "image/png": ".png",
                "image/webp": ".webp",
                "image/gif": ".gif",
                "video/mp4": ".mp4",
                "video/quicktime": ".mov",
                "video/x-msvideo": ".avi",
            }[mime_type]
            # A deterministic name avoids creating duplicate remote copies.
            # The deployed Bridge stores files inside its configured Скрины folder.
            remote_path = f"publishing_{digest}{canonical_extension}"
            def verify_remote_copy() -> None:
                # A metadata/size match is not enough: verify the actual bytes.
                with tempfile.TemporaryDirectory(prefix="aimp-verify-") as temp_dir:
                    self.download_file(
                        remote_path,
                        Path(temp_dir) / filename,
                        expected_sha256=digest,
                    )

            try:
                link = _bridge_request({
                    "action": "upload_link",
                    "path": remote_path,
                    "content_type": mime_type,
                    "overwrite": False,
                })
                upload_url = link.get("upload_url")
                if link.get("method") != "PUT" or not isinstance(upload_url, str):
                    raise StorageAdapterError("Bridge не вернул корректную ссылку PUT-загрузки.")
                try:
                    _put_signed_url(upload_url, spool, size, mime_type)
                except UploadConfirmationTimeout:
                    try:
                        verify_remote_copy()
                    except StorageAdapterError as verify_error:
                        # Do not blindly retry: the original PUT may have succeeded.
                        # The deterministic key prevents duplicate names, and a retry
                        # without knowing the remote state could overwrite/duplicate data.
                        raise StorageAdapterError(
                            "Все байты были переданы, но подтверждение Яндекс Диска задержалось. "
                            "Проверка файла по SHA-256 не завершилась успешно; повторная отправка "
                            "остановлена, чтобы не создать дубликат. Проверьте файл на Диске."
                        ) from verify_error
                    # Matching remote bytes confirm success despite the lost PUT response.
            except BridgeRequestError as exc:
                # A previous identical upload may already occupy this SHA-256 path.
                # Reuse it only after downloading and checking its actual checksum.
                if exc.upstream_status != 409:
                    raise
                verify_remote_copy()
            info = self.get_file_info(remote_path)
            if info["size"] != size or info["content_type"] != mime_type:
                raise StorageAdapterError("Проверка загруженного файла не совпала с исходником.")
            return {
                "media_key": uuid.uuid4().hex,
                "original_name": filename,
                "stored_name": REMOTE_PREFIX + remote_path,
                "mime_type": mime_type,
                "size_bytes": size,
                "sha256": digest,
                "path": None,
                "storage_provider": "yandex_disk",
            }
        finally:
            spool.close()

    def download_file(
        self,
        path: str,
        destination: str | Path,
        expected_sha256: str | None = None,
    ) -> Path:
        path = self._safe_remote_path(path)
        # Use the deployed Bridge's established "get" contract. It returns
        # inline bytes for small files and a signed URL for larger files.
        result = _bridge_request({"action": "get", "path": path})
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.downloading")
        digest = hashlib.sha256()
        written = 0
        expected_size = int(result.get("size", 0))
        try:
            if result.get("inline") is True and isinstance(result.get("content_base64"), str):
                try:
                    data = base64.b64decode(result["content_base64"], validate=True)
                except (ValueError, base64.binascii.Error) as exc:
                    raise StorageAdapterError("Bridge вернул повреждённый файл.") from exc
                with temporary.open("xb") as stream:
                    stream.write(data)
                digest.update(data)
                written = len(data)
            else:
                download_url = str(result.get("download_url") or "")
                _validated_yandex_signed_url(download_url, "скачивания")
                try:
                    with urlopen(Request(download_url), timeout=120) as response:
                        # urllib follows redirects; validate the final destination too.
                        final_url = response.geturl() if hasattr(response, "geturl") else download_url
                        _validated_yandex_signed_url(final_url, "скачивания")
                        with temporary.open("xb") as stream:
                            while True:
                                chunk = response.read(CHUNK_SIZE)
                                if not chunk:
                                    break
                                written += len(chunk)
                                if written > DEFAULT_MAX_BYTES:
                                    raise StorageAdapterError("Файл превышает допустимый размер 500 МБ.")
                                digest.update(chunk)
                                stream.write(chunk)
                except StorageAdapterError:
                    raise
                except HTTPError as exc:
                    # Report only the HTTP status. Never expose the signed URL,
                    # query string, response headers, or temporary credentials.
                    raise StorageAdapterError(
                        f"Не удалось скачать файл по временной ссылке Bridge (HTTP {exc.code}). "
                        "Ссылка могла истечь либо Яндекс Диск отклонил запрос."
                    ) from exc
                except (URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
                    # Keep diagnostics useful without leaking the signed URL.
                    reason = getattr(exc, "reason", None)
                    detail = type(reason).__name__ if reason is not None else type(exc).__name__
                    error_number = getattr(reason, "errno", None) or getattr(exc, "errno", None)
                    diagnostic = detail
                    if error_number is not None:
                        diagnostic += f"; errno={error_number}"
                    raise StorageAdapterError(
                        f"Не удалось скачать файл по временной ссылке Bridge. Диагностика: {diagnostic}."
                    ) from exc
            if expected_size and written != expected_size:
                raise StorageAdapterError("Размер скачанного файла не совпадает с данными Bridge.")
            if expected_sha256 and digest.hexdigest() != expected_sha256:
                raise StorageAdapterError("Контрольная сумма скачанного файла не совпадает с исходной.")
            os.replace(temporary, target)
            return target
        finally:
            if temporary.exists():
                temporary.unlink()


class StorageAdapter:
    """Single Publishing-facing storage API. Local mode remains the default."""

    def __init__(self, provider: str | None = None):
        self.provider = provider or get_storage_provider()
        if self.provider not in {"local", "yandex_disk"}:
            raise StorageAdapterError("Неподдерживаемый провайдер хранилища.")
        self.bridge = YandexDiskBridge() if self.provider == "yandex_disk" else None

    def save_upload(
        self,
        upload: BinaryIO,
        original_name: str,
        root: str | Path,
        max_bytes: int | None = None,
    ) -> dict[str, object]:
        if self.bridge:
            return self.bridge.upload_stream(upload, original_name, max_bytes)
        return _save_local_upload(upload, original_name, root, max_bytes)

    def check_connection(self, root: str | Path | None = None) -> dict[str, Any]:
        if self.bridge:
            return self.bridge.check_connection()
        directory = Path(root or "data/publishing_media").expanduser()
        directory.mkdir(parents=True, exist_ok=True)
        return {"ok": True, "provider": "local", "path": str(directory.resolve())}

    def list_files(self, root: str | Path = "data/publishing_media", path: str = "") -> list[dict[str, Any]]:
        if self.bridge:
            return list(self.bridge.list_files(path).get("files") or [])
        directory = Path(root).expanduser()
        if not directory.exists():
            return []
        return [
            {
                "name": item.name,
                "path": str(item),
                "size": item.stat().st_size,
                "type": mimetypes.guess_type(item.name)[0] or "application/octet-stream",
            }
            for item in directory.iterdir() if item.is_file()
        ]

    def get_file_info(self, root: str | Path, stored_name: str) -> dict[str, Any]:
        if stored_name.startswith(REMOTE_PREFIX):
            if not self.bridge:
                self.bridge = YandexDiskBridge()
            return self.bridge.get_file_info(stored_name[len(REMOTE_PREFIX):])
        path = resolve_media_path(root, stored_name)
        return {
            "provider": "local",
            "path": str(path),
            "filename": path.name,
            "content_type": mimetypes.guess_type(path.name)[0] or "application/octet-stream",
            "size": path.stat().st_size,
        }


def get_temporary_download_url(stored_name: str) -> str:
    """Get an expiring direct-download URL for a remote Yandex Disk media item.

    Local filesystem media is deliberately not exposed through a public endpoint.
    The returned signed URL must be used immediately and must never be persisted
    or displayed to the user.
    """
    if not stored_name.startswith(REMOTE_PREFIX):
        raise StorageAdapterError(
            "Для передачи изображения в Metricool требуется хранилище Yandex Disk. "
            "Локальные файлы Publisher не открываются в интернет."
        )
    remote_path = stored_name[len(REMOTE_PREFIX):]
    return YandexDiskBridge().get_temporary_download_url(remote_path)


def list_yandex_disk_media_files(path: str = "", *, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
    """List existing media in the configured private Yandex Disk Bridge folder."""
    result = YandexDiskBridge().list_files(path, limit=limit, offset=offset)
    files = result.get("files") or []
    return [item for item in files if isinstance(item, dict)]


def import_remote_media(path: str) -> dict[str, object]:
    """Create a Publishing media record for an existing Yandex Disk file.

    The file remains in its current private Disk folder; only metadata and its
    checksum are registered locally. The bytes are downloaded temporarily to
    validate the actual file before it can be attached to a publication.
    """
    safe_path = YandexDiskBridge._safe_remote_path(path)
    bridge = YandexDiskBridge()
    info = bridge.get_file_info(safe_path)
    mime_type = str(info.get("content_type") or "").split(";", 1)[0].lower()
    if mime_type not in {allowed for values in ALLOWED.values() for allowed in values}:
        raise StorageAdapterError("Тип файла из Яндекс.Диска не поддерживается Publisher.")
    size = int(info.get("size") or 0)
    limit = min(int(_secret_value("PUBLISHING_MAX_UPLOAD_BYTES", str(DEFAULT_MAX_BYTES))), DEFAULT_MAX_BYTES)
    if size < 1 or size > limit:
        raise StorageAdapterError(f"Файл из Яндекс.Диска должен быть не больше {limit // (1024 * 1024)} МБ.")
    filename = Path(safe_path).name
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED or mime_type not in ALLOWED[extension]:
        raise StorageAdapterError("Расширение файла из Яндекс.Диска не соответствует его типу.")
    with tempfile.TemporaryDirectory(prefix="aimp-import-") as temp_dir:
        target = Path(temp_dir) / filename
        bridge.download_file(safe_path, target)
        with target.open("rb") as stream:
            prefix = stream.read(64)
        if _sniff(prefix, extension) != mime_type:
            raise StorageAdapterError("Содержимое файла из Яндекс.Диска не прошло проверку формата.")
        digest_builder = hashlib.sha256()
        with target.open("rb") as stream:
            for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
                digest_builder.update(chunk)
        digest = digest_builder.hexdigest()
    return {
        "media_key": uuid.uuid4().hex,
        "original_name": filename[:255],
        "stored_name": REMOTE_PREFIX + safe_path,
        "mime_type": mime_type,
        "size_bytes": size,
        "sha256": digest,
        "path": None,
        "storage_provider": "yandex_disk",
    }


def get_metricool_media_url(root: str | Path, media: dict[str, Any]) -> str:
    """Get a short-lived Metricool-fetchable URL for remote or local Publisher media.

    Local computer uploads are copied to the private Yandex Disk publishing folder
    only when a GBP publication is confirmed. No local server path is exposed.
    """
    stored_name = str(media.get("stored_name") or "")
    bridge = YandexDiskBridge()
    if stored_name.startswith(REMOTE_PREFIX):
        remote_path = stored_name[len(REMOTE_PREFIX):]
    else:
        with materialize_media(root, media) as local_path:
            with local_path.open("rb") as stream:
                mirrored = bridge.upload_stream(
                    stream,
                    str(media.get("original_name") or local_path.name),
                )
        remote_path = str(mirrored.get("stored_name") or "")[len(REMOTE_PREFIX):]
    if not remote_path:
        raise StorageAdapterError("Не удалось подготовить файл для безопасной передачи в Metricool.")
    return bridge.get_temporary_download_url(remote_path)


def save_upload(
    upload: BinaryIO,
    original_name: str,
    root: str | Path,
    max_bytes: int | None = None,
) -> dict[str, object]:
    return StorageAdapter().save_upload(upload, original_name, root, max_bytes)


@contextmanager
def materialize_media(root: str | Path, media: dict[str, Any]) -> Iterator[Path]:
    """Yield a local path for the worker; remote copies exist only during this context."""
    stored_name = str(media.get("stored_name") or "")
    if stored_name.startswith(REMOTE_PREFIX):
        remote_path = YandexDiskBridge._safe_remote_path(stored_name[len(REMOTE_PREFIX):])
        with tempfile.TemporaryDirectory(prefix="aimp-publishing-") as temp_dir:
            safe_original_name = Path(str(media.get("original_name") or "media")).name
            target = Path(temp_dir) / safe_original_name
            YandexDiskBridge().download_file(
                remote_path,
                target,
                expected_sha256=str(media.get("sha256") or "") or None,
            )
            yield target
        return
    yield resolve_media_path(root, stored_name)


def discard_media(media: dict[str, Any]) -> None:
    """Clean an unregistered local duplicate; remote deletion is not in the Bridge API."""
    if str(media.get("stored_name") or "").startswith(REMOTE_PREFIX):
        return
    if media.get("path"):
        Path(str(media["path"])).unlink(missing_ok=True)


def check_connection(root: str | Path | None = None) -> dict[str, Any]:
    return StorageAdapter().check_connection(root)


def list_files(root: str | Path = "data/publishing_media", path: str = "") -> list[dict[str, Any]]:
    return StorageAdapter().list_files(root, path)


def get_file_info(root: str | Path, stored_name: str) -> dict[str, Any]:
    return StorageAdapter().get_file_info(root, stored_name)
