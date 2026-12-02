"""Private local media storage for the publishing foundation.

Files are not made public and are not uploaded to any social platform.
For production, point PUBLISHING_MEDIA_DIR at durable private storage.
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
}
DEFAULT_MAX_BYTES = 500 * 1024 * 1024


def _sniff(data: bytes, extension: str) -> str:
    if extension == ".mp4" or extension == ".mov":
        if len(data) >= 12 and data[4:8] == b"ftyp":
            return "video/mp4" if extension == ".mp4" else "video/quicktime"
    elif extension in (".jpg", ".jpeg") and data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    elif extension == ".png" and data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    elif extension == ".webp" and len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise ValueError("Формат файла не прошёл проверку сигнатуры.")


def save_upload(upload: BinaryIO, original_name: str, root: str | Path,
                max_bytes: int | None = None) -> dict[str, object]:
    extension = Path(original_name).suffix.lower()
    if extension not in ALLOWED:
        raise ValueError("Разрешены MP4, MOV, JPG, PNG и WEBP.")
    limit = max_bytes or int(os.getenv("PUBLISHING_MAX_UPLOAD_BYTES", DEFAULT_MAX_BYTES))
    data = upload.read(limit + 1)
    if not data:
        raise ValueError("Файл пуст.")
    if len(data) > limit:
        raise ValueError(f"Файл превышает лимит {limit // (1024 * 1024)} МБ.")
    mime_type = _sniff(data, extension)
    digest = hashlib.sha256(data).hexdigest()
    directory = Path(root)
    directory.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{extension}"
    destination = directory / stored_name
    destination.write_bytes(data)
    return {
        "media_key": uuid.uuid4().hex,
        "original_name": Path(original_name).name[:255],
        "stored_name": stored_name,
        "mime_type": mime_type,
        "size_bytes": len(data),
        "sha256": digest,
        "path": str(destination),
    }
