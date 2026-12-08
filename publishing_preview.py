"""Temporary Streamlit entry point for safely previewing publishing UI.

This is a test-only app. It does not publish to social platforms.
Use a separate Streamlit Community Cloud app pointed at this file and this
feature branch; do not change the existing production app configuration.
"""
from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import streamlit as st

from media_library import ensure_media_schema
from publishing.integrated_ui import render_publications_ui

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(
    os.getenv("PUBLISHING_PREVIEW_DATA_DIR", APP_DIR / "data" / "publishing_preview")
).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)

MAIN_DB_FILE = DATA_DIR / "smm_planner_preview.sqlite3"
os.environ.setdefault("PUBLISHING_DB_PATH", str(DATA_DIR / "publishing.sqlite3"))
os.environ.setdefault("PUBLISHING_MEDIA_DIR", str(DATA_DIR / "publishing_media"))
os.environ.setdefault("PUBLISHING_TIMEZONE", "Europe/Moscow")

st.set_page_config(
    page_title="AI MEDIA PRO — предпросмотр публикаций",
    page_icon="📣",
    layout="wide",
)
st.title("AI MEDIA PRO")
st.caption("Изолированный предпросмотр раздела «Публикации и Рассылка»")
st.warning(
    "ТЕСТОВОЕ ПРИЛОЖЕНИЕ. Данные и файлы хранятся отдельно от основного "
    "планировщика. Реальная публикация в социальные сети отключена. "
    "Не загружайте сюда конфиденциальные материалы."
)

ensure_media_schema(MAIN_DB_FILE, APP_DIR)
empty_posts = pd.DataFrame(
    columns=["id", "title", "channel", "pub_date", "content", "hashtags"]
)
render_publications_ui(APP_DIR, MAIN_DB_FILE, empty_posts)
