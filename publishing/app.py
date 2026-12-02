"""Standalone Streamlit UI for preparing publication jobs.

Stage A only: saves drafts/plans locally. No OAuth, scheduler or publishing API.
Run from repository root: streamlit run publishing/app.py
"""
from __future__ import annotations

import os
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import streamlit as st

from publishing.media_store import save_upload
from publishing.store import create_jobs, initialize, list_jobs, list_media, normalize_schedule, register_media

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.getenv("PUBLISHING_DB_PATH", ROOT / "data" / "publishing.sqlite3"))
MEDIA_DIR = Path(os.getenv("PUBLISHING_MEDIA_DIR", ROOT / "data" / "publishing_media"))
DEFAULT_ZONE = os.getenv("PUBLISHING_TIMEZONE", "Europe/Moscow")
PLATFORM_LABELS = {
    "YouTube": "youtube",
    "TikTok": "tiktok",
    "Instagram": "instagram",
    "Facebook": "facebook",
    "VK": "vk",
    "Telegram": "telegram",
}

st.set_page_config(page_title="AI MEDIA PRO — Публикации", page_icon="📣", layout="wide")
initialize(DB_PATH)

st.title("📣 AI MEDIA PRO — Публикации")
st.caption("Foundation 0.1.0 · подготовка постов и очереди")
st.warning(
    "Это первый этап: здесь можно подготовить и сохранить публикации. "
    "Реальная отправка, подключение аккаунтов и автоматический запуск по расписанию пока не включены."
)

with st.expander("1. Подготовить публикацию", expanded=True):
    upload = st.file_uploader(
        "Видео или обложка",
        type=["mp4", "mov", "jpg", "jpeg", "png", "webp"],
        help="Файл хранится приватно в локальном хранилище приложения. Он не отправляется в соцсети.",
    )
    title = st.text_input("Название / заголовок")
    caption = st.text_area("Текст поста и хештеги", height=160)
    description = st.text_area("Дополнительное описание для YouTube (необязательно)", height=100)
    selected_labels = st.multiselect("Площадки", list(PLATFORM_LABELS), default=["YouTube"])
    schedule_mode = st.radio("Режим подготовки", ["Черновик", "Запланировать"], horizontal=True)
    timezone_name = st.text_input("Часовой пояс IANA", value=DEFAULT_ZONE, help="Например: Europe/Moscow или Europe/Berlin")
    planned_at = None
    if schedule_mode == "Запланировать":
        col_date, col_time = st.columns(2)
        with col_date:
            planned_date = st.date_input("Дата публикации", value=date.today() + timedelta(days=1), min_value=date.today())
        with col_time:
            planned_time = st.time_input("Время публикации", value=time(12, 0), step=300)
        try:
            local_dt = datetime.combine(planned_date, planned_time)
            planned_at = normalize_schedule(local_dt, timezone_name)
            st.caption(f"Сохранённое время UTC: {planned_at}")
        except ValueError as exc:
            st.error(str(exc))
    if st.button("Сохранить подготовку", type="primary", use_container_width=True):
        if not selected_labels:
            st.error("Выбери хотя бы одну площадку.")
        elif not title.strip() and not caption.strip():
            st.error("Добавь заголовок или текст публикации.")
        elif schedule_mode == "Запланировать" and not planned_at:
            st.error("Проверь часовой пояс и время.")
        else:
            media_key = None
            if upload is not None:
                try:
                    media = save_upload(upload, upload.name, MEDIA_DIR)
                    register_media(DB_PATH, media)
                    media_key = str(media["media_key"])
                except (ValueError, OSError) as exc:
                    st.error(f"Не удалось сохранить медиа: {exc}")
                    st.stop()
            try:
                ids = create_jobs(
                    DB_PATH,
                    platforms=[PLATFORM_LABELS[x] for x in selected_labels],
                    title=title.strip(),
                    caption=caption.strip(),
                    description=description.strip(),
                    media_key=media_key,
                    scheduled_at_utc=planned_at,
                    timezone_name=timezone_name,
                    status="planned" if schedule_mode == "Запланировать" else "draft",
                )
                st.success(f"Подготовлено задач: {len(ids)}. Отправка не выполнялась.")
                st.rerun()
            except (ValueError, OSError) as exc:
                st.error(str(exc))

st.subheader("2. Подготовленные публикации")
jobs = list_jobs(DB_PATH)
if not jobs:
    st.info("Пока нет подготовленных публикаций.")
else:
    labels = {"draft": "Черновик", "planned": "Запланировано (ожидает подключения планировщика)", "cancelled": "Отменено"}
    for job in jobs:
        with st.container(border=True):
            left, right = st.columns([3, 1])
            with left:
                st.markdown(f"**{job['title'] or 'Без заголовка'}** · {job['platform'].upper()}")
                st.caption(job["caption"][:220] if job["caption"] else "Без текста")
                st.caption(f"Медиа: {job['media_name'] or 'не прикреплено'}")
                st.caption(f"Время UTC: {job['scheduled_at_utc'] or 'не задано'} · зона: {job['timezone_name']}")
            with right:
                st.write(labels.get(job["status"], job["status"]))
                st.caption(job["created_at"])
