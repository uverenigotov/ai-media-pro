"""Standalone Streamlit UI for preparing publication jobs.

The UI prepares jobs and displays queue state. It does not publish to platforms.
Run from repository root: streamlit run publishing/app.py
"""
from __future__ import annotations

import os
from datetime import date, datetime, time, timedelta
from pathlib import Path

import streamlit as st

from publishing.media_store import save_upload
from publishing.queue import get_delivery, initialize_queue
from publishing.store import create_jobs, initialize, list_jobs, normalize_schedule, register_media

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
    "MAX": "max",
    "Google Business Profile": "google_business_profile",
    "Яндекс Карты": "yandex_maps",
}

# Только официальные ресурсы платформ. Ссылки не означают, что API уже подключён.
PLATFORM_RESOURCES = {
    "YouTube": {
        "site": "https://www.youtube.com/",
        "cabinet": "https://studio.youtube.com/",
        "api": "https://developers.google.com/youtube/data/reference/rest/v3/videos/insert",
        "guide": "https://support.google.com/youtube/answer/57407?hl=ru",
        "status": "API загрузки видео существует; подключение и OAuth ещё не настроены.",
    },
    "TikTok": {
        "site": "https://www.tiktok.com/",
        "cabinet": "https://www.tiktok.com/creator-center",
        "api": "https://developers.tiktok.com/products/content-posting-api/",
        "guide": "https://developers.tiktok.com/docs/en/content-posting-api-get-started",
        "status": "Direct Post требует одобрения приложения и разрешения video.publish; без аудита публикации ограничиваются приватным просмотром.",
    },
    "Instagram": {
        "site": "https://www.instagram.com/",
        "cabinet": "https://business.facebook.com/latest/home",
        "api": "https://developers.facebook.com/docs/instagram-platform/content-publishing/",
        "guide": "https://business.facebook.com/business/learn/lessons/introduction-meta-business-suite",
        "status": "API предназначен для профессиональных аккаунтов; медиа должны быть доступны Meta по публичному URL.",
    },
    "Facebook": {
        "site": "https://www.facebook.com/",
        "cabinet": "https://business.facebook.com/latest/home",
        "api": "https://developers.facebook.com/docs/pages-api/posts/",
        "guide": "https://business.facebook.com/business/learn/lessons/introduction-meta-business-suite",
        "status": "Для публикации через API нужны Page access token и разрешения Meta. Instagram и Facebook можно планировать вместе через Meta Business Suite.",
    },
    "VK": {
        "site": "https://vk.com/",
        "cabinet": "https://vk.com/groups?act=manage",
        "api": "https://dev.vk.com/ru/method/wall.post",
        "guide": "https://dev.vk.com/ru",
        "status": "Метод wall.post документирован; токен и права сообщества ещё не подключены.",
    },
    "Telegram": {
        "site": "https://web.telegram.org/",
        "cabinet": "https://t.me/BotFather",
        "api": "https://core.telegram.org/bots/api",
        "guide": "https://core.telegram.org/bots/features",
        "status": "Bot API позволяет боту отправлять сообщения в доступные ему чаты и каналы; это не универсальная публикация в личный профиль.",
    },
    "MAX": {
        "site": "https://max.ru/",
        "cabinet": "https://business.max.ru/",
        "api": "https://dev.max.ru/docs-api",
        "guide": "https://dev.max.ru/docs",
        "status": "Официальный Bot API поддерживает отправку сообщений; доступ зависит от бота и прав в чате/канале.",
    },
    "Google Business Profile": {
        "site": "https://www.google.com/business/",
        "cabinet": "https://business.google.com/",
        "api": "https://developers.google.com/my-business/content/posts-data",
        "guide": "https://developers.google.com/my-business/content/prereqs",
        "status": "API localPosts существует, но доступ к Business Profile API требует одобрения проекта Google.",
    },
    "Яндекс Карты": {
        "site": "https://yandex.ru/maps/",
        "cabinet": "https://business.yandex.ru/",
        "api": None,
        "guide": "https://yandex.ru/support/business-priority/ru/",
        "status": "Официальный кабинет и справка доступны. Публичный API для автоматической публикации постов в Картах не подтверждён; пока планируем ручной переход в кабинет.",
    },
}

PLATFORM_CONNECTION_STATUS = {
    "YouTube": "Не подключено · API доступен, нужен OAuth",
    "TikTok": "Не подключено · требуется одобрение и аудит приложения",
    "Instagram": "Не подключено · нужен профессиональный аккаунт и OAuth Meta",
    "Facebook": "Не подключено · нужна Страница, токен и разрешения Meta",
    "VK": "Не подключено · нужен токен и доступ сообщества",
    "Telegram": "Не подключено · нужен бот с правами публикации в канале",
    "MAX": "Не подключено · нужен бот с правом отправки в канал/чат",
    "Google Business Profile": "Не подключено · требуется одобрение API Google",
    "Яндекс Карты": "Ручной режим · публичный API автопостинга не подтверждён",
}

DELIVERY_LABELS = {
    "pending": "В очереди — ожидает worker",
    "processing": "Обрабатывается",
    "published": "Опубликовано",
    "failed": "Ошибка — нужна проверка",
    "cancelled": "Отменено",
}

st.set_page_config(page_title="AI MEDIA PRO — Публикации", page_icon="📣", layout="wide")
initialize(DB_PATH)
initialize_queue(DB_PATH)

st.title("📣 AI MEDIA PRO — Публикации")
st.caption("Foundation 0.2.0 · подготовка, постоянная очередь и приватное хранилище")
st.warning(
    "Очередь сохраняет задания и показывает готовые к обработке публикации. "
    "Платформенные API и серверный запуск worker ещё не подключены: публикации не выполняются."
)

st.subheader("Подключение социальных площадок")
st.caption("Статус показывает реальное состояние интеграции в AI MEDIA PRO. Справочные ссылки ниже не означают, что авторизация или отправка уже настроены.")
st.table([
    {"Площадка": name, "Состояние": PLATFORM_CONNECTION_STATUS[name]}
    for name in PLATFORM_LABELS
])

with st.expander("Справочник платформ: сайты, кабинеты, API и инструкции", expanded=False):
    st.caption("Все ссылки ведут на официальные ресурсы. Статус описывает доступность API, а не факт подключения к AI MEDIA PRO.")
    for platform_name, resources in PLATFORM_RESOURCES.items():
        with st.container(border=True):
            st.markdown(f"**{platform_name}**")
            links = [
                f"[Официальный сайт]({resources['site']})",
                f"[Кабинет / управление]({resources['cabinet']})",
            ]
            if resources.get("api"):
                links.append(f"[Документация API]({resources['api']})")
            links.append(f"[Инструкция / справка]({resources['guide']})")
            st.markdown(" · ".join(links))
            st.caption(resources["status"])
    st.info(
        "Instagram + Facebook: Meta Business Suite позволяет выбрать обе площадки для одной публикации. "
        "Если позже подключим собственные API-адаптеры, будем вести отдельный статус доставки для каждой площадки, "
        "чтобы не отправлять один и тот же пост дважды."
    )
if "data" in MEDIA_DIR.parts:
    st.info(
        "Сейчас используется локальный каталог медиа. Для сохранности после перезапуска облачного "
        "контейнера PUBLISHING_MEDIA_DIR и PUBLISHING_DB_PATH нужно направить на постоянный приватный диск."
    )

with st.expander("1. Подготовить публикацию", expanded=True):
    upload = st.file_uploader(
        "Видео или обложка",
        type=["mp4", "mov", "jpg", "jpeg", "png", "webp"],
        help="Файл хранится приватно в настроенном каталоге. Он не отправляется в соцсети.",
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
            planned_time = st.time_input("Время публикации", value=time(12, 0), step=timedelta(minutes=5))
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
                    media_key = register_media(DB_PATH, media)
                    if media_key != media["media_key"]:
                        Path(str(media["path"])).unlink(missing_ok=True)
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
                initialize_queue(DB_PATH)
                st.success(f"Подготовлено задач: {len(ids)}. Отправка не выполнялась.")
                st.rerun()
            except (ValueError, OSError) as exc:
                st.error(str(exc))

st.subheader("2. Подготовленные публикации")
jobs = list_jobs(DB_PATH)
if not jobs:
    st.info("Пока нет подготовленных публикаций.")
else:
    labels = {"draft": "Черновик", "planned": "Запланировано", "cancelled": "Отменено"}
    for job in jobs:
        with st.container(border=True):
            left, right = st.columns([3, 1])
            with left:
                st.markdown(f"**{job['title'] or 'Без заголовка'}** · {job['platform'].upper()}")
                st.caption(job["caption"][:220] if job["caption"] else "Без текста")
                st.caption(f"Медиа: {job['media_name'] or 'не прикреплено'}")
                st.caption(f"Время UTC: {job['scheduled_at_utc'] or 'не задано'} · зона: {job['timezone_name']}")
            with right:
                delivery = get_delivery(DB_PATH, job["job_id"]) if job["status"] == "planned" else None
                st.write(DELIVERY_LABELS.get(delivery["status"], labels[job["status"]]) if delivery else labels[job["status"]])
                if delivery:
                    st.caption(f"Попытки worker: {delivery['attempts']}")
                    if delivery.get("safe_error_message"):
                        st.caption(delivery["safe_error_message"])
                st.caption(job["created_at"])
