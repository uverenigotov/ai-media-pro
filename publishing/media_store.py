"""Private media storage for publishing.

The configured root must be a persistent private volume in production. This
module never makes uploaded files public or sends them to a social platform.
"""
from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path
from typing import BinaryIO

ALLOWED = {
    ".mp4": ("video/mp4",),
    ".mov": ("video/quicktime",),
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
    if extension in (".jpg", ".jpeg") and data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if extension == ".png" and data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if extension == ".webp" and len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if extension == ".gif" and data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    raise ValueError("Формат файла не прошёл проверку сигнатуры.")


def save_upload(upload: BinaryIO, original_name: str, root: str | Path,
                max_bytes: int | None = None) -> dict[str, object]:
    extension = Path(original_name).suffix.lower()
    if extension not in ALLOWED:
        raise ValueError("Разрешены MP4, MOV, JPG, PNG, WEBP и GIF.")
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
