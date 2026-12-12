"""Shared Streamlit picker for the AI MEDIA PRO Yandex Disk media library.

The Yandex Disk Bridge is the shared source of truth. Streamlit Cloud app
filesystems are ephemeral and are deliberately used only as per-project caches.
"""
from __future__ import annotations

import os
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import streamlit as st

from yandex_disk_bridge import (
    DEFAULT_BRIDGE_URL,
    YandexDiskBridgeError,
    get_file_from_yandex_disk,
    list_yandex_disk_files,
)

MAX_IMPORT_BYTES = 250 * 1024 * 1024
MAX_LIST_LIMIT = 500


def _secret(name: str, fallback: str = "") -> str:
    try:
        value = st.secrets.get(name, "")
    except Exception:
        value = ""
    return str(value or os.environ.get(name, fallback) or fallback).strip()


def _parent_path(path: str) -> str:
    clean = (path or "").strip("/")
    return clean.rsplit("/", 1)[0] if "/" in clean else ""


def _format_size(value: Any) -> str:
    try:
        size = max(0, int(value or 0))
    except (TypeError, ValueError):
        size = 0
    return f"{size / 1024 / 1024:.1f} МБ"


def render_yandex_disk_picker(
    *,
    key_prefix: str,
    allowed_extensions: set[str] | frozenset[str],
    wrap_expander: bool = True,
    enable_folder_navigation: bool = True,
) -> list[dict[str, Any]]:
    """Render a navigable shared Yandex Disk picker and return downloaded files.

    ``enable_folder_navigation`` is accepted for compatibility with Video Studio;
    folder navigation remains available in every shared picker instance.
    """
    imported: list[dict[str, Any]] = []
    container = (
        st.expander("🗂️ Единая медиатека · Яндекс.Диск", expanded=True)
        if wrap_expander else nullcontext()
    )
    with container:
        api_key = _secret("YANDEX_DISK_BRIDGE_API_KEY")
        bridge_url = _secret("YANDEX_DISK_BRIDGE_URL", DEFAULT_BRIDGE_URL)

        if not api_key:
            st.error(
                "Не найден YANDEX_DISK_BRIDGE_API_KEY в Secrets этого приложения. "
                "Проверьте Secrets именно Video Engine Lite; сам ключ сюда не отправляйте."
            )
            return imported
        if not bridge_url:
            st.error("Не задан YANDEX_DISK_BRIDGE_URL.")
            return imported

        parsed_url = urlparse(bridge_url)
        if parsed_url.scheme != "https" or not parsed_url.netloc:
            st.error("YANDEX_DISK_BRIDGE_URL должен быть корректным HTTPS-адресом.")
            return imported

        folder_key = f"{key_prefix}_disk_folder"
        cache_key = f"{key_prefix}_disk_listing"
        if folder_key not in st.session_state:
            st.session_state[folder_key] = ""

        folder = str(st.session_state.get(folder_key, "") or "").strip("/")
        refresh = st.button(
            "↻ Обновить список файлов",
            key=f"{key_prefix}_disk_refresh",
        )
        cached = st.session_state.get(cache_key)

        if refresh or not isinstance(cached, dict) or cached.get("path") != folder:
            try:
                cached = list_yandex_disk_files(
                    api_key=api_key,
                    bridge_url=bridge_url,
                    path=folder,
                    limit=MAX_LIST_LIMIT,
                    timeout=30,
                )
                st.session_state[cache_key] = cached
            except Exception as exc:
                st.error(
                    "Не удалось получить список с Яндекс.Диска. "
                    f"Ответ моста: {exc}"
                )
                st.caption(
                    f"Проверяемый адрес: {parsed_url.netloc}. "
                    "Ключ не отображается и не выводится в журнал."
                )
                return imported

        folders = cached.get("folders", []) if isinstance(cached, dict) else []
        folder_options = [folder]
        parent = _parent_path(folder)
        if folder != parent:
            folder_options.append(parent)
        for item in folders:
            child_path = str(item.get("path") or "").strip("/")
            if child_path and child_path not in folder_options:
                folder_options.append(child_path)

        def folder_label(value: str) -> str:
            if value == "":
                return "📁 Скрины (корневая папка)"
            if value == parent and folder != parent:
                return "⬅ На уровень выше"
            return "📂 " + value.rsplit("/", 1)[-1]

        st.selectbox(
            "Навигация по папкам Яндекс.Диска",
            options=folder_options,
            format_func=folder_label,
            key=folder_key,
            help="Выберите подпапку для перехода. Верхний пункт возвращает на уровень выше.",
        )
        st.caption(
            "Путь: Яндекс.Диск / Скрины"
            + (f" / {folder}" if folder else "")
        )

        files = cached.get("files", []) if isinstance(cached, dict) else []
        allowed = {("." + ext.lstrip(".")).lower() for ext in allowed_extensions}
        supported_files = [
            item for item in files
            if Path(str(item.get("name", ""))).suffix.lower() in allowed
        ]
        video_ext = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v"}
        video_files = [
            item for item in files
            if Path(str(item.get("name", ""))).suffix.lower() in video_ext
            and Path(str(item.get("name", ""))).suffix.lower() not in allowed
        ]
        other_files = [
            item for item in files
            if Path(str(item.get("name", ""))).suffix.lower() not in allowed
            and Path(str(item.get("name", ""))).suffix.lower() not in video_ext
        ]

        st.markdown(
            f"**В текущей папке:** {len(files)} файлов · "
            f"**подходят Video Engine Lite:** {len(supported_files)}"
        )
        if cached.get("has_more"):
            st.warning(
                f"В папке больше {MAX_LIST_LIMIT} записей. "
                "Сейчас показана первая страница списка."
            )
        if folders:
            st.caption("Подпапок: " + str(len(folders)))

        if video_files:
            with st.expander(f"🎬 Видео для монтажа в Video Studio ({len(video_files)})"):
                st.caption(
                    "Эти видеоролики доступны на Яндекс.Диске, но не импортируются "
                    "в Video Engine Lite. Для монтажа откройте Video Studio."
                )
                for item in video_files[:50]:
                    st.write(
                        f"• {item.get('name', 'Без имени')} · "
                        f"{_format_size(item.get('size'))}"
                    )
                if len(video_files) > 50:
                    st.caption(f"Показаны первые 50 из {len(video_files)} видео.")

        if other_files:
            with st.expander(f"Другие файлы, не поддерживаемые этим редактором ({len(other_files)})"):
                for item in other_files[:50]:
                    st.write(
                        f"• {item.get('name', 'Без имени')} · "
                        f"{_format_size(item.get('size'))} · "
                        f"{Path(str(item.get('name', ''))).suffix.lower() or 'без расширения'}"
                    )
                if len(other_files) > 50:
                    st.caption(f"Показаны первые 50 из {len(other_files)} файлов.")

        if not supported_files:
            st.warning(
                "Подходящих файлов в этой папке не найдено. "
                "Откройте подпапку или проверьте наличие JPG, PNG, WEBP, GIF "
                "либо MP3, WAV, M4A, AAC, OGG, FLAC."
            )
            return imported

        by_path = {
            str(item.get("path") or item.get("name")): item
            for item in supported_files
        }
        selected = st.multiselect(
            "Выберите материалы для текущего проекта",
            options=list(by_path),
            format_func=lambda path: (
                f"{by_path[path]['name']} · "
                f"{_format_size(by_path[path].get('size'))}"
            ),
            key=f"{key_prefix}_disk_selected",
        )
        too_large = [
            by_path[path]["name"] for path in selected
            if int(by_path[path].get("size") or 0) > MAX_IMPORT_BYTES
        ]
        if too_large:
            st.warning(
                "Файлы больше 250 МБ не загружаются через редактор: "
                + ", ".join(too_large)
            )

        if st.button(
            "Добавить выбранные файлы в проект",
            key=f"{key_prefix}_disk_import",
            disabled=not selected or bool(too_large),
            type="primary",
        ):
            progress = st.progress(0, text="Загружаю материалы с Яндекс.Диска…")
            for index, remote_path in enumerate(selected):
                try:
                    data, metadata = get_file_from_yandex_disk(
                        remote_path,
                        api_key=api_key,
                        bridge_url=bridge_url,
                        timeout=90,
                        max_file_bytes=MAX_IMPORT_BYTES,
                    )
                    imported.append({
                        "data": data,
                        "filename": metadata["filename"],
                        "content_type": metadata["content_type"],
                        "remote_path": remote_path,
                        "modified": metadata.get("modified") or "",
                    })
                except (YandexDiskBridgeError, ValueError, OSError) as exc:
                    st.error(f"{by_path[remote_path]['name']}: {exc}")
                progress.progress(
                    (index + 1) / len(selected),
                    text=f"Обработано {index + 1} из {len(selected)}",
                )
            progress.empty()
            if imported:
                st.success(f"В проект добавлено файлов: {len(imported)}.")
    return imported
