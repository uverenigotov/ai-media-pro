"""Local media library and handoff package for AI MEDIA PRO.

No external storage or paid services are used. On Streamlit Community Cloud,
the app filesystem may be ephemeral; download important files regularly.
"""
from __future__ import annotations

import hashlib
import io
import json
import mimetypes
import re
import sqlite3
import uuid
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any


ALLOWED_IMAGE_TYPES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def ensure_media_schema(db_file: str | Path, app_dir: str | Path) -> None:
    root = Path(app_dir)
    (root / "media_library" / "assets").mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(db_file))) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS media_assets (
                id TEXT PRIMARY KEY,
                original_name TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                relative_path TEXT NOT NULL,
                mime_type TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                source TEXT NOT NULL,
                prompt TEXT DEFAULT '',
                sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def _safe_name(name: str) -> str:
    name = Path(name or "media").name
    cleaned = re.sub(r"[^A-Za-z0-9А-Яа-я._-]+", "_", name).strip("._")
    return cleaned[:100] or "media"


def save_asset_bytes(
    db_file: str | Path,
    app_dir: str | Path,
    data: bytes,
    *,
    original_name: str,
    mime_type: str,
    source: str = "upload",
    prompt: str = "",
) -> dict[str, Any]:
    if not data:
        raise ValueError("Файл пустой.")
    if mime_type not in ALLOWED_IMAGE_TYPES:
        guessed, _ = mimetypes.guess_type(original_name)
        mime_type = guessed or mime_type
    if mime_type not in ALLOWED_IMAGE_TYPES:
        raise ValueError("Поддерживаются PNG, JPG, WEBP и GIF.")
    if len(data) > 25 * 1024 * 1024:
        raise ValueError("Максимальный размер одного изображения — 25 МБ.")

    asset_id = uuid.uuid4().hex
    ext = ALLOWED_IMAGE_TYPES[mime_type]
    stored_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{asset_id[:8]}{ext}"
    relative_path = str(Path("media_library") / "assets" / stored_name)
    root = Path(app_dir).resolve()
    target = (root / relative_path).resolve()
    if root not in target.parents:
        raise ValueError("Недопустимый путь к файлу.")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)

    record = {
        "id": asset_id,
        "original_name": _safe_name(original_name),
        "stored_name": stored_name,
        "relative_path": relative_path.replace("\\", "/"),
        "mime_type": mime_type,
        "size_bytes": len(data),
        "source": source,
        "prompt": prompt or "",
        "sha256": hashlib.sha256(data).hexdigest(),
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    try:
        with closing(sqlite3.connect(str(db_file))) as conn:
            conn.execute(
                """
                INSERT INTO media_assets
                (id, original_name, stored_name, relative_path, mime_type,
                 size_bytes, source, prompt, sha256, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["id"], record["original_name"], record["stored_name"],
                    record["relative_path"], record["mime_type"], record["size_bytes"],
                    record["source"], record["prompt"], record["sha256"], record["created_at"],
                ),
            )
            conn.commit()
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return record


def list_media_assets(db_file: str | Path) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(str(db_file))) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM media_assets ORDER BY created_at DESC, id DESC"
        ).fetchall()
    return [dict(row) for row in rows]


def get_media_asset(db_file: str | Path, asset_id: str) -> dict[str, Any] | None:
    with closing(sqlite3.connect(str(db_file))) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM media_assets WHERE id = ?", (asset_id,)).fetchone()
    return dict(row) if row else None


def read_media_asset(app_dir: str | Path, asset: dict[str, Any]) -> bytes:
    root = Path(app_dir).resolve()
    target = (root / asset["relative_path"]).resolve()
    if root not in target.parents or not target.is_file():
        raise FileNotFoundError("Файл медиатеки не найден. Возможно, временное хранилище было очищено.")
    return target.read_bytes()


def asset_by_relative_path(db_file: str | Path, relative_path: str) -> dict[str, Any] | None:
    if not relative_path or relative_path.startswith(("http://", "https://")):
        return None
    with closing(sqlite3.connect(str(db_file))) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM media_assets WHERE relative_path = ?",
            (relative_path.replace("\\", "/"),),
        ).fetchone()
    return dict(row) if row else None


def build_video_handoff_zip(
    db_file: str | Path,
    app_dir: str | Path,
    asset_ids: list[str],
) -> bytes:
    selected = []
    for asset_id in asset_ids:
        asset = get_media_asset(db_file, asset_id)
        if asset:
            selected.append(asset)
    if not selected:
        raise ValueError("Выберите хотя бы одно изображение для передачи в Video Engine.")

    buffer = io.BytesIO()
    manifest = {
        "format": "AI_MEDIA_PRO_VIDEO_HANDOFF",
        "format_version": "1.0",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "target": "AI MEDIA PRO Video Engine Lite 1.0.3",
        "note": (
            "This is a portable asset handoff package. It does not modify or auto-control "
            "Video Engine Lite. Import the images using the engine's existing Add Image control."
        ),
        "assets": [],
    }
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for index, asset in enumerate(selected, start=1):
            data = read_media_asset(app_dir, asset)
            ext = ALLOWED_IMAGE_TYPES.get(asset["mime_type"], ".img")
            package_name = f"assets/scene_{index:02d}{ext}"
            archive.writestr(package_name, data)
            manifest["assets"].append({
                "asset_id": asset["id"],
                "file": package_name,
                "original_name": asset["original_name"],
                "source": asset["source"],
                "prompt": asset["prompt"],
                "created_at": asset["created_at"],
                "sha256": asset["sha256"],
            })
        archive.writestr(
            "manifest.json",
            json.dumps(manifest, ensure_ascii=False, indent=2),
        )
        archive.writestr(
            "IMPORT_README_RU.txt",
            "AI MEDIA PRO — пакет передачи изображений в Video Engine Lite 1.0.3\n\n"
            "1. Распакуйте архив в отдельную папку.\n"
            "2. Откройте Video Engine Lite 1.0.3.\n"
            "3. Добавьте изображения из папки assets/ через штатную кнопку «Добавить изображение».\n"
            "4. Порядок scene_01, scene_02 и т.д. соответствует списку в manifest.json.\n\n"
            "Оригинальный Video Engine Lite не изменяется. Пакет не является прямым API-подключением.\n"
            "Для автоматического управления интерфейсом/проектом нужна отдельная проверенная интеграция с исходным кодом движка.\n"
        )
    return buffer.getvalue()
