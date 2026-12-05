"""Local media library and handoff package for AI MEDIA PRO.

No external storage or paid services are used. On Streamlit Community Cloud,
the app filesystem may be ephemeral; download important files regularly.
"""
from __future__ import annotations

import hashlib
import io
import json
import mimetypes
import os
import re
import shutil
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


def get_media_root(app_dir: str | Path) -> Path:
    """Return the configured asset directory; cloud/local default stays app-relative."""
    configured = os.environ.get("AI_MEDIA_PRO_MEDIA_DIR", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path(app_dir).resolve() / "media_library" / "assets").resolve()


def ensure_media_schema(db_file: str | Path, app_dir: str | Path) -> None:
    get_media_root(app_dir).mkdir(parents=True, exist_ok=True)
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
        # External-source links are additive: the existing media_assets schema and
        # historical records remain unchanged.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS media_asset_sources (
                provider TEXT NOT NULL,
                remote_path TEXT NOT NULL,
                asset_id TEXT NOT NULL,
                remote_modified TEXT DEFAULT '',
                remote_size INTEGER DEFAULT 0,
                remote_sha256 TEXT DEFAULT '',
                synced_at TEXT NOT NULL,
                PRIMARY KEY (provider, remote_path)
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
    # Keep the historical DB path format so existing post/media links remain valid.
    relative_path = str(Path("media_library") / "assets" / stored_name)
    media_root = get_media_root(app_dir)
    target = (media_root / stored_name).resolve()
    if media_root not in target.parents:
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


def find_media_asset_by_sha256(db_file: str | Path, sha256: str) -> dict[str, Any] | None:
    """Find an existing media record by its content hash."""
    if not sha256:
        return None
    with closing(sqlite3.connect(str(db_file))) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM media_assets WHERE sha256 = ? ORDER BY created_at ASC LIMIT 1",
            (sha256,),
        ).fetchone()
    return dict(row) if row else None


def link_external_media_asset(
    db_file: str | Path,
    *,
    asset_id: str,
    provider: str,
    remote_path: str,
    remote_modified: str = "",
    remote_size: int = 0,
    remote_sha256: str = "",
) -> None:
    """Remember which external file supplied a media asset, without changing its file."""
    provider = (provider or "").strip()
    remote_path = (remote_path or "").strip()
    if not provider or not remote_path or not asset_id:
        raise ValueError("Для внешней связи нужны provider, remote_path и asset_id.")
    if chr(92) in remote_path or remote_path.startswith("/") or any(part in {"", ".", ".."} for part in remote_path.split("/")):
        raise ValueError("Недопустимый путь внешнего файла.")
    with closing(sqlite3.connect(str(db_file))) as conn:
        conn.execute(
            """
            INSERT INTO media_asset_sources
            (provider, remote_path, asset_id, remote_modified, remote_size, remote_sha256, synced_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(provider, remote_path) DO UPDATE SET
                asset_id = excluded.asset_id,
                remote_modified = excluded.remote_modified,
                remote_size = excluded.remote_size,
                remote_sha256 = excluded.remote_sha256,
                synced_at = excluded.synced_at
            """,
            (
                provider, remote_path, asset_id, remote_modified or "",
                max(0, int(remote_size or 0)), remote_sha256 or "",
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        conn.commit()


def get_external_media_source(
    db_file: str | Path,
    asset_id: str,
    provider: str | None = None,
) -> dict[str, Any] | None:
    """Return the most recent external source link for an asset."""
    with closing(sqlite3.connect(str(db_file))) as conn:
        conn.row_factory = sqlite3.Row
        if provider:
            row = conn.execute(
                """
                SELECT * FROM media_asset_sources
                WHERE asset_id = ? AND provider = ?
                ORDER BY synced_at DESC LIMIT 1
                """,
                (asset_id, provider),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT * FROM media_asset_sources
                WHERE asset_id = ? ORDER BY synced_at DESC LIMIT 1
                """,
                (asset_id,),
            ).fetchone()
    return dict(row) if row else None


def import_external_image_bytes(
    db_file: str | Path,
    app_dir: str | Path,
    data: bytes,
    *,
    original_name: str,
    mime_type: str,
    provider: str,
    remote_path: str,
    remote_modified: str = "",
    remote_size: int = 0,
) -> dict[str, Any]:
    """Import an external image once by SHA-256 and preserve its remote origin."""
    if not data:
        raise ValueError("Файл пустой.")
    digest = hashlib.sha256(data).hexdigest()
    existing = find_media_asset_by_sha256(db_file, digest)
    if existing:
        asset = existing
        already_imported = True
    else:
        asset = save_asset_bytes(
            db_file, app_dir, data,
            original_name=original_name,
            mime_type=mime_type,
            source=provider,
        )
        already_imported = False
    link_external_media_asset(
        db_file,
        asset_id=asset["id"],
        provider=provider,
        remote_path=remote_path,
        remote_modified=remote_modified,
        remote_size=remote_size or len(data),
        remote_sha256=digest,
    )
    result = dict(asset)
    result["already_imported"] = already_imported
    result["remote_path"] = remote_path
    return result


def _resolve_asset_path(app_dir: str | Path, asset: dict[str, Any]) -> Path:
    """Prefer the configured media root, then fall back to the legacy project path."""
    media_root = get_media_root(app_dir)
    stored_name = Path(str(asset.get("stored_name") or "")).name
    candidates = []
    if stored_name:
        candidates.append((media_root / stored_name).resolve())
    app_root = Path(app_dir).resolve()
    relative = Path(str(asset.get("relative_path") or ""))
    legacy = (app_root / relative).resolve()
    if app_root in legacy.parents:
        candidates.append(legacy)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("Файл медиатеки не найден. Проверьте путь хранения или восстановите файл.")


def read_media_asset(app_dir: str | Path, asset: dict[str, Any]) -> bytes:
    return _resolve_asset_path(app_dir, asset).read_bytes()


def copy_legacy_assets_to_external(app_dir: str | Path) -> dict[str, int]:
    """Copy old project-local assets to configured storage without deleting originals."""
    app_root = Path(app_dir).resolve()
    legacy_dir = app_root / "media_library" / "assets"
    target_dir = get_media_root(app_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    skipped = 0
    if not legacy_dir.exists() or legacy_dir.resolve() == target_dir.resolve():
        return {"copied": 0, "skipped": 0}
    for source in legacy_dir.iterdir():
        if not source.is_file():
            continue
        target = target_dir / source.name
        if target.exists():
            if hashlib.sha256(target.read_bytes()).digest() != hashlib.sha256(source.read_bytes()).digest():
                raise FileExistsError(f"Файл с таким именем уже существует и отличается: {target}")
            skipped += 1
            continue
        shutil.copy2(source, target)
        if hashlib.sha256(target.read_bytes()).digest() != hashlib.sha256(source.read_bytes()).digest():
            target.unlink(missing_ok=True)
            raise IOError(f"Проверка копирования не прошла: {source.name}")
        copied += 1
    return {"copied": copied, "skipped": skipped}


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
