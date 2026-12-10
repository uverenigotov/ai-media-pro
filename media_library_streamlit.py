"""Shared Streamlit picker for the AI MEDIA PRO Yandex Disk media library.

The Yandex Disk Bridge is the shared source of truth. Streamlit Cloud app
filesystems are ephemeral and are deliberately used only as per-project caches.
"""
from __future__ import annotations

import os
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import streamlit as st

from yandex_disk_bridge import (
    DEFAULT_BRIDGE_URL,
    YandexDiskBridgeError,
    get_file_from_yandex_disk,
    list_yandex_disk_files,
)

MAX_IMPORT_BYTES = 250 * 1024 * 1024


def _secret(name: str, fallback: str = "") -> str:
    try:
        value = st.secrets.get(name, "")
    except Exception:
        value = ""
    return str(value or os.environ.get(name, fallback) or fallback).strip()


def render_yandex_disk_picker(
    *,
    key_prefix: str,
    allowed_extensions: set[str] | frozenset[str],
    wrap_expander: bool = True,
    enable_folder_navigation: bool = False,
) -> list[dict[str, Any]]:
    """Render a shared Yandex Disk picker and return newly downloaded project files."""
    imported: list[dict[str, Any]] = []
    container = st.expander("🗂️ Единая медиатека · Яндекс.Диск", expanded=False) if wrap_expander else nullcontext()
    with container:
        api_key = _secret("YANDEX_DISK_BRIDGE_API_KEY")
        bridge_url = _secret("YANDEX_DISK_BRIDGE_URL", DEFAULT_BRIDGE_URL)
        if not api_key:
            st.warning(
                "Для подключения медиатеки добавьте YANDEX_DISK_BRIDGE_API_KEY "
                "в Secrets этого приложения Streamlit Cloud. Сам ключ сюда не отправляйте."
            )
            return imported

        folder_key = f"{key_prefix}_disk_folder"
        folder = st.text_input(
            "Папка внутри «Скрины» на Яндекс.Диске",
            key=folder_key,
            help="Оставьте пустым для корневой папки «Скрины». Для подпапки укажите относительный путь.",
        )
        cache_key = f"{key_prefix}_disk_listing"
        refresh = st.button("Обновить список файлов", key=f"{key_prefix}_disk_refresh")
        cached = st.session_state.get(cache_key)
        if refresh or not isinstance(cached, dict) or cached.get("path") != folder.strip("/"):
            try:
                cached = list_yandex_disk_files(
                    api_key=api_key,
                    bridge_url=bridge_url,
                    path=folder.strip("/"),
                    limit=500,
                    timeout=30,
                )
                st.session_state[cache_key] = cached
            except Exception as exc:
                st.error(f"Не удалось открыть медиатеку Яндекс.Диска: {exc}")
                return imported

        folders = cached.get("folders", [])
        if folders:
            if enable_folder_navigation:
                folder_options = {
                    str(item.get("path") or "/".join(x for x in (folder.strip("/"), item.get("name", "")) if x)):
                    str(item.get("name", ""))
                    for item in folders
                }
                folder_select_key = f"{key_prefix}_disk_open_folder"

                def _open_selected_folder() -> None:
                    target = st.session_state.get(folder_select_key, "")
                    if target:
                        st.session_state[folder_key] = target
                        st.session_state[folder_select_key] = ""

                def _open_parent_folder() -> None:
                    current = str(st.session_state.get(folder_key, "")).strip("/")
                    parts = current.split("/") if current else []
                    st.session_state[folder_key] = "/".join(parts[:-1])
                    st.session_state[folder_select_key] = ""

                st.selectbox(
                    "Перейти в подпапку",
                    options=[""] + list(folder_options),
                    format_func=lambda value: "— текущая папка —" if not value else folder_options[value],
                    key=folder_select_key,
                    on_change=_open_selected_folder,
                    help="Выберите папку, чтобы открыть её содержимое на Яндекс.Диске.",
                )
                if folder.strip("/"):
                    st.button(
                        "⬆ На уровень выше",
                        key=f"{key_prefix}_disk_parent",
                        on_click=_open_parent_folder,
                    )
            st.caption("Подпапки: " + " · ".join(item.get("name", "") for item in folders[:20]))
        allowed = {("." + ext.lstrip(".")).lower() for ext in allowed_extensions}
        files = [
            item for item in cached.get("files", [])
            if Path(item.get("name", "")).suffix.lower() in allowed
        ]
        if not files:
            st.info("В этой папке пока нет файлов подходящих форматов.")
            return imported

        by_path = {item["path"]: item for item in files}
        selected = st.multiselect(
            "Выберите материалы для текущего проекта",
            options=list(by_path),
            format_func=lambda path: (
                f"{by_path[path]['name']} · "
                f"{by_path[path].get('size', 0) / 1024 / 1024:.1f} МБ"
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
