import os
import re
import json
import sqlite3
import pandas as pd
import datetime
import calendar as calendar_module
import urllib.parse
import urllib.request
import streamlit as st
from publishing.metricool_oauth import process_streamlit_callback


from branding import apply_brand_watermark
from media_library import (ensure_media_schema, save_asset_bytes, list_media_assets, get_media_asset, read_media_asset, asset_by_relative_path, build_video_handoff_zip, get_external_media_source)
from yandex_disk_bridge import get_file_from_yandex_disk, import_yandex_disk_image, list_yandex_disk_files
from yandex_disk_upload import upload_file_to_yandex_disk

# ==========================================
# 1. DATABASE MANAGEMENT (Единая база SQLite)
# ==========================================
APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_FILE = os.path.join(APP_DIR, "smm_planner.db")
STATUS_OPTIONS = ["💡 Идея", "✍️ В работе", "✅ Готов к публикации", "🚀 Опубликован"]
def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    table_existed = c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='posts'"
    ).fetchone() is not None
    c.execute('''
        CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            channel TEXT,
            rubric TEXT,
            pub_date TEXT,
            status TEXT,
            content TEXT,
            hashtags TEXT,
            media_url TEXT,
            author TEXT,
            created_at TEXT
        )
    ''')

    # Демо-записи создаются только при первом создании таблицы.
    # Если пользователь удалил все свои публикации, они не появятся снова.
    if not table_existed:
        demo_posts = [
            (
                "5 проверенных способов повысить конверсию в соцсетях",
                "Telegram",
                "🛠 Полезные советы",
                (datetime.date.today() + datetime.timedelta(days=1)).strftime("%Y-%m-%d"),
                "✅ Готов к публикации",
                "Как превратить подписчиков в постоянных клиентов? Разбираем 5 простых и эффективных шагов: от сильного оффера до продуманного призыва к действию.",
                "#маркетинг #smm #конверсия #бизнес #продажи",
                "https://images.unsplash.com/photo-1460925895917-afdab827c52f",
                "SMM Эксперт",
                datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
            ),
            (
                "Запуск новой линейки продуктов: Специальное предложение",
                "VK",
                "🔥 Акции и Услуги",
                datetime.date.today().strftime("%Y-%m-%d"),
                "✍️ В работе",
                "Мы подвели итоги сезона и готовы представить вам наше главное обновление! Узнайте первыми о новых возможностях и скидках до конца недели.",
                "#анонс #акция #новинка #продвижение",
                "",
                "Контент-Менеджер",
                datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
            )
        ]
        c.executemany('''
            INSERT INTO posts (title, channel, rubric, pub_date, status, content, hashtags, media_url, author, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', demo_posts)
        conn.commit()
    conn.close()

init_db()
ensure_media_schema(DB_FILE, APP_DIR)

def get_all_posts():
    conn = sqlite3.connect(DB_FILE)
    df = pd.read_sql_query("SELECT * FROM posts ORDER BY pub_date DESC, id DESC", conn)
    conn.close()
    return df

def send_post_to_publishing(post):
    """Hand a planner post and any verified local media asset to Publishing as a safe draft."""
    from publishing.integrated_ui import create_draft_from_source_post

    db_path = os.getenv(
        "PUBLISHING_DB_PATH",
        os.path.join(APP_DIR, "data", "publishing.sqlite3"),
    )
    media_dir = os.getenv(
        "PUBLISHING_MEDIA_DIR",
        os.path.join(APP_DIR, "data", "publishing_media"),
    )
    media_bytes = None
    media_name = ""
    media_type = ""
    media_reference = str(post.get("media_url") or "").strip()
    if media_reference:
        local_asset = asset_by_relative_path(DB_FILE, media_reference)
        if local_asset:
            media_bytes = read_media_asset(APP_DIR, local_asset)
            media_name = str(local_asset.get("original_name") or "planner-media")
            media_type = str(local_asset.get("mime_type") or "")
    result = create_draft_from_source_post(
        db_path,
        post,
        media_bytes=media_bytes,
        media_name=media_name,
        media_type=media_type,
        media_dir=media_dir,
    )
    result["media_attached"] = bool(media_bytes) and bool(result.get("media_attached", True))
    result["media_reference_present"] = bool(media_reference)
    return result

def get_publishing_calendar_jobs():
    """Read planned Publishing jobs from the configured SQLite/Neon store."""
    db_path = os.getenv(
        "PUBLISHING_DB_PATH",
        os.path.join(APP_DIR, "data", "publishing.sqlite3")
    )
    try:
        from publishing.store import connect, get_database_provider

        provider = get_database_provider()
        if provider == "sqlite" and not os.path.isfile(db_path):
            return []
        with connect(db_path) as conn:
            if getattr(conn, "is_postgres", False):
                tables = {
                    row["table_name"] for row in conn.execute(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = 'public'"
                    ).fetchall()
                }
            else:
                tables = {
                    row["name"] for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
            if not {"publication_jobs", "publishing_media"}.issubset(tables):
                return []
            rows = conn.execute(
                """
                SELECT
                    j.job_id AS job_id,
                    j.source_post_id AS source_post_id,
                    j.platform AS platform,
                    j.title AS title,
                    j.caption AS caption,
                    j.scheduled_at_utc AS scheduled_at_utc,
                    j.timezone_name AS timezone_name,
                    m.original_name AS original_name
                FROM publication_jobs AS j
                LEFT JOIN publishing_media AS m ON m.media_key = j.media_key
                WHERE j.status = 'planned'
                  AND j.scheduled_at_utc IS NOT NULL
                ORDER BY j.scheduled_at_utc ASC, j.platform ASC
                """
            ).fetchall()
    except Exception:
        return []

    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    platform_labels = {
        "youtube": "YouTube",
        "tiktok": "TikTok",
        "instagram": "Instagram",
        "facebook": "Facebook",
        "vk": "VK",
        "telegram": "Telegram",
        "max": "MAX",
        "google_business_profile": "Google Business Profile",
        "yandex_maps": "Яндекс Карты",
    }
    scheduled_jobs = []
    for row in rows:
        try:
            scheduled_utc = datetime.datetime.fromisoformat(str(row["scheduled_at_utc"]))
            if scheduled_utc.tzinfo is None:
                continue
            timezone_name = str(row["timezone_name"] or "UTC")
            try:
                local_zone = ZoneInfo(timezone_name)
            except ZoneInfoNotFoundError:
                local_zone = datetime.timezone.utc
                timezone_name = "UTC"
            local_time = scheduled_utc.astimezone(local_zone)
        except (TypeError, ValueError, OverflowError):
            continue

        title = str(row["title"] or "").strip()
        if not title:
            title = str(row["caption"] or "").strip().replace("\n", " ")[:90]
        scheduled_jobs.append({
            "job_id": str(row["job_id"]),
            "source_post_id": str(row["source_post_id"]) if row["source_post_id"] is not None else "",
            "platform": platform_labels.get(str(row["platform"]), str(row["platform"])),
            "title": title or "Без заголовка",
            "scheduled_date": local_time.date().isoformat(),
            "scheduled_time": local_time.strftime("%H:%M"),
            "timezone_name": timezone_name,
            "media_name": str(row["original_name"] or ""),
        })
    return scheduled_jobs
def save_new_post(title, channel, rubric, pub_date, status, content, hashtags="", media_url="", author="SMM ИИ"):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''
        INSERT INTO posts (title, channel, rubric, pub_date, status, content, hashtags, media_url, author, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (title, channel, rubric, str(pub_date), status, content, hashtags, media_url, author, datetime.datetime.now().strftime("%Y-%m-%d %H:%M")))
    conn.commit()
    conn.close()

def update_post_status(post_id, new_status):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("UPDATE posts SET status = ? WHERE id = ?", (new_status, post_id))
    conn.commit()
    conn.close()

def update_post(post_id, title, channel, rubric, pub_date, status, content, hashtags, media_url, author):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("""
        UPDATE posts
        SET title = ?, channel = ?, rubric = ?, pub_date = ?, status = ?,
            content = ?, hashtags = ?, media_url = ?, author = ?
        WHERE id = ?
    """, (title, channel, rubric, str(pub_date), status, content, hashtags, media_url, author, post_id))
    conn.commit()
    conn.close()

def delete_post(post_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("DELETE FROM posts WHERE id = ?", (post_id,))
    conn.commit()
    conn.close()

# ==========================================
# 2. CONFIGURATION & CUSTOM STYLES
# ==========================================
st.set_page_config(
    page_title="AI MEDIA PRO — Создавай. Генерируй. Продвигай.",
    page_icon="🚀",
    layout="wide",
    initial_sidebar_state="expanded"
)

# OAuth callbacks must be processed before the sidebar chooses the active page.
process_streamlit_callback(st)

st.markdown("""
<style>
    .stApp { background: radial-gradient(circle at 8% 0%, #eef2ff 0, #f8faff 38%, #f5f7fc 100%); }
    .header-banner {
        background: linear-gradient(118deg, #101936 0%, #29256f 48%, #315bdc 100%);
        color: white; padding: 30px 34px; border-radius: 20px;
        box-shadow: 0 14px 34px rgba(35, 45, 110, 0.20);
        margin-bottom: 24px; border: 1px solid rgba(255,255,255,.18);
        position: relative; overflow: hidden;
    }
    .header-banner h1 { color: #FFFFFF !important; font-size: 2.35rem; font-weight: 850; margin: 0; letter-spacing: .02em; }
    .header-banner p { color: #dbeafe; margin-top: 8px; font-size: 1.08rem; }
    .dashboard-heading { margin: 8px 0 18px; }
    .dashboard-heading h2 { color: #172554; font-size: 1.55rem; margin: 0 0 5px; }
    .dashboard-heading p { color: #64748b; margin: 0; }
    .dashboard-card {
        min-height: 154px; padding: 20px; margin: 0 0 10px;
        border: 1px solid #dfe6f5; border-radius: 18px;
        background: linear-gradient(145deg, rgba(255,255,255,.98), rgba(246,248,255,.96));
        box-shadow: 0 8px 22px rgba(31, 48, 96, .07);
    }
    .dashboard-icon { font-size: 1.9rem; margin-bottom: 8px; }
    .dashboard-title { color: #18264a; font-size: 1.12rem; font-weight: 750; margin-bottom: 6px; }
    .dashboard-desc { color: #64748b; font-size: .91rem; line-height: 1.45; }
    [data-testid="stSidebar"] { background: linear-gradient(180deg, #f7f8ff 0%, #eef2ff 100%); }
    .badge-idea { background-color: #FEF3C7; color: #92400E; padding: 4px 12px; border-radius: 20px; font-weight: 600; font-size: 0.85rem; }
    .badge-work { background-color: #DBEAFE; color: #1E40AF; padding: 4px 12px; border-radius: 20px; font-weight: 600; font-size: 0.85rem; }
    .badge-ready { background-color: #D1FAE5; color: #065F46; padding: 4px 12px; border-radius: 20px; font-weight: 600; font-size: 0.85rem; }
    .badge-published { background-color: #E0E7FF; color: #3730A3; padding: 4px 12px; border-radius: 20px; font-weight: 600; font-size: 0.85rem; }
    .preview-box { background-color: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 16px; padding: 22px; box-shadow: 0 4px 15px rgba(0,0,0,0.04); }
    .metric-card { background: white; padding: 20px; border-radius: 12px; text-align: center; border: 1px solid #E2E8F0; box-shadow: 0 2px 4px rgba(0,0,0,0.02); }
    .metric-value { font-size: 2rem; font-weight: 800; color: #0F172A; }
    .metric-label { color: #64748B; font-size: 0.9rem; font-weight: 500; margin-top: 4px; }
</style>
""", unsafe_allow_html=True)

st.markdown("""
<div class="header-banner">
    <h1>✦ AI MEDIA PRO</h1>
    <p>Создавай. Генерируй. Продвигай. &nbsp;|&nbsp; Единая платформа управления контентом</p>
</div>
""", unsafe_allow_html=True)

# ==========================================
# 3. NAVIGATION SIDEBAR
# ==========================================
st.sidebar.markdown("## ✦ AI MEDIA PRO")
st.sidebar.caption("Единый центр управления")
def navigate_to(menu_name: str):
    st.session_state["main_navigation"] = menu_name

menu = st.sidebar.radio(
    "Разделы платформы:",
    [
        "🏠 Главная панель",
        "📅 Календарь и Сетка", 
        "✍ PRO Редактор и AI-Генератор", 
        "📦 Архив и База Сохраненных Постов",
        "🗂 Медиатека и Video Engine",
        "📣 Публикации и Рассылка",
        "🐍 Змеелов — Мониторинг конкурентов",
        "⚙️ Настройки и Инструкция"
    ],
    key="main_navigation"
)

# ==========================================
# MODULE 1: КАЛЕНДАРЬ И СЕТКА ПУБЛИКАЦИЙ
# ==========================================
if menu == "🏠 Главная панель":
    st.markdown(
        "<div class='dashboard-heading'><h2>ЕДИНЫЙ ИНТЕРФЕЙС УПРАВЛЕНИЯ</h2>"
        "<p>Все основные инструменты AI MEDIA PRO — в одном месте.</p></div>",
        unsafe_allow_html=True
    )
    row1 = st.columns(3)
    cards1 = [
        ("✍️", "Контент и планирование", "Календарь, редактор и AI-подготовка публикаций."),
        ("🎨", "Графика и дизайн", "AI-обложки, иллюстрации и визуальные материалы."),
        ("🗂️", "Медиатека", "Единое хранение изображений и материалов проекта."),
    ]
    for col, card in zip(row1, cards1):
        with col:
            st.markdown(
                f"<div class='dashboard-card'><div class='dashboard-icon'>{card[0]}</div>"
                f"<div class='dashboard-title'>{card[1]}</div>"
                f"<div class='dashboard-desc'>{card[2]}</div></div>",
                unsafe_allow_html=True
            )
    with row1[0]:
        st.button("Открыть календарь", key="home_calendar", use_container_width=True,
                  on_click=navigate_to, args=("📅 Календарь и Сетка",))
    with row1[1]:
        st.button("Открыть графику и дизайн", key="home_graphics", use_container_width=True,
                  on_click=navigate_to, args=("✍ PRO Редактор и AI-Генератор",))
        st.caption("В редакторе выберите вкладку «🎨 AI-Обложки и Иллюстрации».")
    with row1[2]:
        st.button("Открыть медиатеку", key="home_media", use_container_width=True,
                  on_click=navigate_to, args=("🗂 Медиатека и Video Engine",))

    row2 = st.columns(3)
    cards2 = [
        ("📣", "Публикации", "Подготовка, очередь и управление размещением контента."),
        ("🎬", "Video Studio", "Монтаж и подготовка видеоматериалов."),
        ("⚡", "Video Engine Lite", "Лёгкий видеоредактор для быстрой сборки роликов."),
    ]
    for col, card in zip(row2, cards2):
        with col:
            st.markdown(
                f"<div class='dashboard-card'><div class='dashboard-icon'>{card[0]}</div>"
                f"<div class='dashboard-title'>{card[1]}</div>"
                f"<div class='dashboard-desc'>{card[2]}</div></div>",
                unsafe_allow_html=True
            )
    with row2[0]:
        st.button("Открыть публикации", key="home_publishing", use_container_width=True,
                  on_click=navigate_to, args=("📣 Публикации и Рассылка",))
    with row2[1]:
        st.page_link("pages/01_Видео_Студия.py", label="Открыть Video Studio",
                     icon="🎬", use_container_width=True)
    with row2[2]:
        st.page_link("pages/02_Video_Engine_Lite.py", label="Открыть Video Engine Lite",
                     icon="⚡", use_container_width=True)

    row3 = st.columns(3)
    with row3[0]:
        st.markdown(
            "<div class='dashboard-card'><div class='dashboard-icon'>🐍</div>"
            "<div class='dashboard-title'>Змеелов</div>"
            "<div class='dashboard-desc'>Мониторинг поисковой выдачи, конкурентов и собственной рекламы.</div></div>",
            unsafe_allow_html=True
        )
        st.button("Открыть Змеелова", key="home_serp_monitor", use_container_width=True,
                  on_click=navigate_to, args=("🐍 Змеелов — Мониторинг конкурентов",))

    st.markdown("---")
    st.caption("Архив и настройки доступны в боковой навигации.")
elif menu == "📅 Календарь и Сетка":
    st.subheader("📅 Контент-Календарь и Сетка Публикаций")
    
    df = get_all_posts()
    publishing_jobs = get_publishing_calendar_jobs()
    
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        st.markdown(f'<div class="metric-card"><div class="metric-value">{len(df)}</div><div class="metric-label">Всего публикаций</div></div>', unsafe_allow_html=True)
    with col2:
        ready_cnt = len(df[df['status'] == '✅ Готов к публикации'])
        st.markdown(f'<div class="metric-card"><div class="metric-value" style="color: #059669;">{ready_cnt}</div><div class="metric-label">Готовы к выходу</div></div>', unsafe_allow_html=True)
    with col3:
        pub_cnt = len(df[df['status'] == '🚀 Опубликован'])
        st.markdown(f'<div class="metric-card"><div class="metric-value" style="color: #2563EB;">{pub_cnt}</div><div class="metric-label">Опубликовано</div></div>', unsafe_allow_html=True)
    with col4:
        work_cnt = len(df[df['status'].isin(['💡 Идея', '✍️ В работе'])])
        st.markdown(f'<div class="metric-card"><div class="metric-value" style="color: #D97706;">{work_cnt}</div><div class="metric-label">Черновики и идеи</div></div>', unsafe_allow_html=True)
    
    st.write("")
    
    f_col1, f_col2, f_col3 = st.columns(3)
    with f_col1:
        channels = ["Все"] + list(df['channel'].dropna().unique()) if not df.empty else ["Все"]
        selected_channel = st.selectbox("Канал / Платформа:", channels)
    with f_col2:
        statuses = ["Все"] + list(df['status'].dropna().unique()) if not df.empty else ["Все"]
        selected_status = st.selectbox("Статус поста:", statuses)
    with f_col3:
        search_kw = st.text_input("🔍 Поиск по заголовку или тексту:", "")
    
    filtered_df = df.copy()
    if not filtered_df.empty:
        if selected_channel != "Все":
            filtered_df = filtered_df[filtered_df['channel'] == selected_channel]
        if selected_status != "Все":
            filtered_df = filtered_df[filtered_df['status'] == selected_status]
        if search_kw:
            filtered_df = filtered_df[
                filtered_df['title'].str.contains(search_kw, case=False, na=False) | 
                filtered_df['content'].str.contains(search_kw, case=False, na=False)
            ]
    
    st.markdown("---")
    
    view_mode = st.radio("Режим отображения:", ["📋 Список постов (Feed View)", "📆 Календарная сетка по датам"], horizontal=True)
    
    if view_mode == "📋 Список постов (Feed View)":
        if filtered_df.empty:
            st.info("Посты не найдены по текущим фильтрам.")
        else:
            for idx, row in filtered_df.iterrows():
                status_class = "badge-idea"
                if "Готов" in str(row['status']): status_class = "badge-ready"
                elif "Опубликован" in str(row['status']): status_class = "badge-published"
                elif "работе" in str(row['status']): status_class = "badge-work"
                
                with st.expander(f"📌 [{row['pub_date']}] {row['channel']} • {row['title']} ({row['status']})"):
                    c_col1, c_col2 = st.columns([3, 1])
                    with c_col1:
                        st.markdown(f"**Рубрика:** {row['rubric']} | **Автор:** {row['author']}")
                        st.markdown("**Текст поста:**")
                        st.text(str(row['content'] or ""))
                        if row['hashtags']:
                            st.markdown(f"*Хэштеги:* {row['hashtags']}")
                        if row['media_url']:
                            local_asset = asset_by_relative_path(DB_FILE, str(row['media_url']))
                            try:
                                if local_asset:
                                    st.image(read_media_asset(APP_DIR, local_asset), caption="Медиафайл / Обложка", use_container_width=True)
                                else:
                                    st.image(row['media_url'], caption="Медиафайл / Обложка", use_container_width=True)
                            except Exception:
                                st.warning("Не удалось загрузить медиафайл. Проверьте ссылку или восстановите файл медиатеки.")

                    with c_col2:
                        st.markdown(f"**Статус:** {row['status']}")
                        current_status = str(row['status'])
                        status_index = STATUS_OPTIONS.index(current_status) if current_status in STATUS_OPTIONS else 0
                        new_st = st.selectbox(
                            "Изменить статус:",
                            STATUS_OPTIONS,
                            index=status_index,
                            key=f"st_change_{row['id']}"
                        )
                        if new_st != row['status']:
                            update_post_status(row['id'], new_st)
                            st.success("Статус обновлён!")
                            st.rerun()

                    with st.form(key=f"edit_post_form_{row['id']}"):
                        st.markdown("**Редактирование публикации**")
                        edit_title_saved = st.text_input("Заголовок", value=str(row['title'] or ""))
                        edit_channel_saved = st.selectbox(
                            "Платформа",
                            ["Telegram", "VK", "Google Business Profile", "Яндекс Карты", "Instagram"],
                            index=(["Telegram", "VK", "Google Business Profile", "Яндекс Карты", "Instagram"].index(row['channel'])
                                   if row['channel'] in ["Telegram", "VK", "Google Business Profile", "Яндекс Карты", "Instagram"] else 0),
                            key=f"edit_channel_{row['id']}"
                        )
                        edit_rubric_saved = st.text_input("Рубрика", value=str(row['rubric'] or ""))
                        try:
                            saved_date = datetime.date.fromisoformat(str(row['pub_date']))
                        except (TypeError, ValueError):
                            saved_date = datetime.date.today()
                        edit_date_saved = st.date_input("Дата публикации", value=saved_date, key=f"edit_date_{row['id']}")
                        edit_status_saved = st.selectbox(
                            "Статус",
                            STATUS_OPTIONS,
                            index=status_index,
                            key=f"edit_status_{row['id']}"
                        )
                        edit_content_saved = st.text_area("Текст публикации", value=str(row['content'] or ""), height=220, key=f"edit_content_{row['id']}")
                        edit_tags_saved = st.text_input("Хэштеги", value=str(row['hashtags'] or ""), key=f"edit_tags_{row['id']}")
                        edit_media_saved = st.text_input("Ссылка на медиа (или путь)", value=str(row['media_url'] or ""), key=f"edit_media_{row['id']}")
                        edit_assets = list_media_assets(DB_FILE)
                        edit_asset_labels = ["— Оставить ссылку вручную —"] + [f"{a['id']} | {a['original_name']}" for a in edit_assets]
                        edit_asset_choice = st.selectbox("Прикрепить файл из медиатеки", edit_asset_labels, key=f"edit_asset_{row['id']}")
                        edit_author_saved = st.text_input("Автор", value=str(row['author'] or ""), key=f"edit_author_{row['id']}")
                        save_edit = st.form_submit_button("💾 Сохранить изменения", type="primary")
                        if save_edit:
                            if not edit_title_saved.strip() or not edit_content_saved.strip():
                                st.error("Заполни заголовок и текст публикации.")
                            else:
                                update_post(
                                    row['id'], edit_title_saved.strip(), edit_channel_saved,
                                    edit_rubric_saved.strip(), edit_date_saved, edit_status_saved,
                                    edit_content_saved, edit_tags_saved,
                                    (get_media_asset(DB_FILE, edit_asset_choice.split(" | ", 1)[0]) or {}).get("relative_path", edit_media_saved) if edit_asset_choice != "— Оставить ссылку вручную —" else edit_media_saved,
                                    edit_author_saved
                                )
                                st.success("Изменения сохранены.")
                                st.rerun()

                    action_col, delete_col = st.columns(2)
                    with action_col:
                        if st.button("📣 В публикатор", key=f"send_to_publishing_{row['id']}"):
                            try:
                                result = send_post_to_publishing(row.to_dict())
                                if result["created"]:
                                    st.success(
                                        "Черновик и медиа переданы в единый публикатор. Отправка не выполнялась."
                                        if result.get("media_attached")
                                        else "Черновик передан в единый публикатор. Отправка не выполнялась."
                                    )
                                    if result.get("media_reference_present") and not result.get("media_attached"):
                                        st.warning("Медиа не перенесено: ссылка или путь не распознаны как локальный файл медиатеки. Прикрепите файл в публикаторе вручную.")
                                else:
                                    st.info("Для этого поста и площадки задание уже есть в публикаторе.")
                            except Exception as exc:
                                st.error(f"Не удалось передать пост: {exc}")
                    with delete_col:
                        if st.button("🗑 Удалить публикацию", key=f"del_{row['id']}"):
                            delete_post(row['id'])
                            st.success("Публикация удалена.")
                            st.rerun()

        if publishing_jobs:
            st.markdown("### 📣 Запланировано в Publishing")
            st.caption("Задания берутся из отдельной базы Publishing и показываются по локальному времени каждого задания.")
            for job in publishing_jobs:
                with st.container(border=True):
                    st.markdown(f"**{job['scheduled_date']} · {job['scheduled_time']} · {job['platform']}**")
                    st.write(job["title"])
                    if job["source_post_id"]:
                        st.caption(f"Связь с исходным постом планировщика: #{job['source_post_id']}")
                    if job["media_name"]:
                        st.caption(f"Медиа: {job['media_name']}")
    else:
        st.markdown("### 🗓 Календарь публикаций")
        month_anchor = st.date_input(
            "Выбери любой день нужного месяца",
            value=datetime.date.today().replace(day=1),
            key="calendar_month_anchor"
        )
        if filtered_df.empty and not publishing_jobs:
            st.info("Нет постов или запланированных заданий для отображения.")
        else:
            month_weeks = calendar_module.monthcalendar(month_anchor.year, month_anchor.month)
            day_names = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
            header_cols = st.columns(7)
            for day_col, day_name in zip(header_cols, day_names):
                day_col.markdown(f"**{day_name}**")
            for week in month_weeks:
                day_cols = st.columns(7)
                for day_col, day_number in zip(day_cols, week):
                    with day_col:
                        if day_number == 0:
                            st.caption(" ")
                            continue
                        current_day = datetime.date(month_anchor.year, month_anchor.month, day_number)
                        day_key = current_day.isoformat()
                        day_posts = filtered_df[filtered_df["pub_date"] == day_key]
                        day_jobs = [
                            job for job in publishing_jobs
                            if job["scheduled_date"] == day_key
                        ]
                        st.markdown(f"**{day_number}**")
                        if day_posts.empty and not day_jobs:
                            st.caption("—")
                        else:
                            for _, post in day_posts.iterrows():
                                st.markdown(f"**{post['channel']}**")
                                st.caption(str(post["title"]))
                                st.caption(str(post["status"]))
                                if st.button(
                                    "📣 В публикатор",
                                    key=f"calendar_send_to_publishing_{post['id']}",
                                    use_container_width=True,
                                ):
                                    try:
                                        result = send_post_to_publishing(post.to_dict())
                                        if result["created"]:
                                            st.success(
                                                "Черновик и медиа переданы в публикатор. Отправка не выполнялась."
                                                if result.get("media_attached")
                                                else "Черновик передан в публикатор. Отправка не выполнялась."
                                            )
                                            if result.get("media_reference_present") and not result.get("media_attached"):
                                                st.warning("Медиа не перенесено: ссылка или путь не распознаны как локальный файл медиатеки. Прикрепите файл в публикаторе вручную.")
                                        else:
                                            st.info("Задание для этого поста уже есть в публикаторе.")
                                    except Exception as exc:
                                        st.error(f"Не удалось передать пост: {exc}")
                            for job in day_jobs:
                                st.markdown(f"**📣 {job['scheduled_time']} · {job['platform']}**")
                                st.caption(job["title"])
                                st.caption("Запланировано · Publishing")
                                if job["source_post_id"]:
                                    st.caption(f"Исходный пост #{job['source_post_id']}")

# ==========================================
# MODULE 2: PRO РЕДАКТОР И AI-ГЕНЕРАТОР
# ==========================================
elif menu == "✍ PRO Редактор и AI-Генератор":
    st.subheader("✍️ Профессиональный Редактор и AI-Конструктор")
    
    tab1, tab2, tab3, tab4 = st.tabs([
        "🪄 Универсальный AI-Конструктор", 
        "👁 Live-Предпросмотр и Ручной Ввод", 
        "🤖 Генерация текста через Gemini AI",
        "🎨 AI-Обложки и Иллюстрации"
    ])
    
    with tab1:
        st.markdown("#### 🧩 Конструктор промптов под любой бизнес / проект")
        
        col_a, col_b = st.columns(2)
        with col_a:
            b_brand = st.text_input("Название компании / проекта / бренда:", "ЭкоМаркет", key="b_brand")
            b_channel = st.selectbox("Платформа:", ["Telegram", "VK", "Google Business Profile", "Яндекс Карты", "Instagram"], key="b_channel")
            b_rubric = st.selectbox("Рубрика:", ["🛠 Полезные советы", "🔥 Акции и Скидки", "⭐ Кейсы и Отзывы", "💡 Обзор продукта", "🚀 Новости компании"], key="b_rubric")
            b_pain = st.text_area("Проблема / Боль целевой аудитории:", "Нехватка времени на приготовление полезной и здоровой еды дома.", key="b_pain")
            
        with col_b:
            b_solution = st.text_area("Ваше решение / Продукт:", "Готовые наборы полезных рационов с доставкой за 30 минут.", key="b_solution")
            b_tone = st.selectbox("Тональность (Tone of Voice):", ["Экспертная и убедительная", "Дружелюбная и заботливая", "Энергичная и продающая", "Лаконичная и деловая"], key="b_tone")
            b_cta = st.text_input("Призыв к действию (CTA):", "Закажите пробный набор со скидкой 20% по ссылке в профиле!", key="b_cta")
            b_author = st.text_input("Автор поста:", "Команда бренда", key="b_author")

        generated_prompt = f"""Ты — профессиональный SMM-копирайтер. Подготовь один окончательный пост, полностью готовый к публикации на платформе {b_channel}.

Данные для поста:
Компания / бренд: «{b_brand}».
Рубрика: {b_rubric}.
Тональность: {b_tone}.
Проблема аудитории: {b_pain}
Решение / продукт: {b_solution}
Призыв к действию: {b_cta}

ОБЯЗАТЕЛЬНЫЙ ФОРМАТ ОТВЕТА:
— Выведи ТОЛЬКО готовый текст публикации, начиная с заголовка или первой фразы поста.
— Не выводи роль, платформу, язык, тему, требования, техническое задание или описание своей задачи.
— Не показывай план, структуру, этапы Hook / Problem / Solution / Benefits / CTA, варианты заголовков, пояснения, анализ или самопроверку.
— Не пиши вступления вроде «Вот готовый пост» и заключения от себя.
— Сохраняй в тексте заглушки [НОМЕР ТЕЛЕФОНА], [АДРЕС], [ССЫЛКА] дословно, если они присутствуют во входных данных: пользователь заполнит их вручную. Не заменяй и не удаляй эти заглушки.
— Не выдумывай цены, скидки, статистику, сроки, гарантии, контакты и другие факты.
— В самом конце поста обязательно добавь все эти хэштеги, без изменений и пропусков: #smm #контент #продвижение #армавиртелеремонт #ремонтlcdtv #ремонтledtv #вейбкодинг #parfiloff #уверениготов.
— Перед отправкой проверь, что ответ содержит только публикацию и ничего больше. Не показывай эту проверку пользователю."""

        st.markdown("##### 🚀 Сформированный промпт для нейросети:")
        st.code(generated_prompt, language="text")

    with tab2:
        st.markdown("#### ✏️ Ручное редактирование и моментальный предпросмотр")
        
        e_col1, e_col2 = st.columns([1.1, 0.9])
        
        with e_col1:
            edit_title = st.text_input("Заголовок поста:", "Как начать питаться правильно без лишних затрат времени?", key="edit_title")
            
            c_row1, c_row2 = st.columns(2)
            with c_row1:
                edit_channel = st.selectbox("Платформа:", ["Telegram", "VK", "Google Business Profile", "Яндекс Карты"], index=0, key="edit_channel")
                edit_rubric = st.selectbox("Рубрика:", ["🛠 Полезные советы", "🔥 Акции и Услуги", "⭐ Кейсы и Истории"], index=0, key="edit_rubric")
            with c_row2:
                edit_date = st.date_input("Дата публикации:", datetime.date.today() + datetime.timedelta(days=1), key="edit_date")
                edit_status = st.selectbox("Статус:", STATUS_OPTIONS, index=2, key="edit_status")
            
            edit_content = st.text_area("Текст поста:", 
                "🥗 Правильное питание — это не сложно, если подход к нему системный!\n\n"
                "Многие считают, что ЗОЖ требует часов стояния у плиты. Но главный секрет заключается в правильном планировании меню на неделю вперед.\n\n"
                "Вот 3 простых правила:\n"
                "1️⃣ Готовьте базовые ингредиенты заранее.\n"
                "2️⃣ Используйте замороженные овощные смеси.\n"
                "3️⃣ Доверьте доставку рационов профессионалам.\n\n"
                "👉 Переходите на наш сайт и получите скидку на первый заказ!", height=200, key="edit_content")
            
            edit_tags = st.text_input("Хэштеги:", "#smm #контент #продвижение #армавиртелеремонт #ремонтlcdtv #ремонтledtv #вейбкодинг #parfiloff #уверениготов", key="edit_tags")
            edit_media = st.text_input("Ссылка на медиа/фото:", "", key="edit_media")
            editor_assets = list_media_assets(DB_FILE)
            editor_asset_labels = ["— Использовать ссылку выше —"] + [f"{a['id']} | {a['original_name']}" for a in editor_assets]
            last_asset_id = st.session_state.get("last_generated_asset_id", "")
            preferred_asset_label = next((label for label in editor_asset_labels if label.startswith(last_asset_id + " | ")), None)
            editor_asset_default = editor_asset_labels.index(preferred_asset_label) if preferred_asset_label else 0
            editor_asset_choice = st.selectbox("Или выбрать изображение из медиатеки", editor_asset_labels, index=editor_asset_default, key=f"editor_asset_choice_{last_asset_id or 'none'}")
            edit_author_name = st.text_input("Автор:", "SMM Менеджер", key="edit_author_name")
            
            if st.button("💾 Сохранить пост в Базу Данных", type="primary", key="save_manual_post"):
                selected_media_path = edit_media
                if editor_asset_choice != "— Использовать ссылку выше —":
                    selected_asset = get_media_asset(DB_FILE, editor_asset_choice.split(" | ", 1)[0])
                    if selected_asset:
                        selected_media_path = selected_asset["relative_path"]
                save_new_post(edit_title, edit_channel, edit_rubric, edit_date, edit_status, edit_content, edit_tags, selected_media_path, edit_author_name)
                st.balloons()
                st.success("🎉 Пост успешно сохранен!")

        with e_col2:
            st.markdown("##### 👁 Предпросмотр публикации")
            with st.container(border=True):
                st.markdown(f"**{edit_author_name}** · {edit_channel} · {edit_date}")
                st.subheader(edit_title)
                st.text(edit_content)
                if edit_tags:
                    st.caption(edit_tags)
            preview_asset_id = editor_asset_choice.split(" | ", 1)[0] if editor_asset_choice != "— Использовать ссылку выше —" else ""
            preview_asset = get_media_asset(DB_FILE, preview_asset_id) if preview_asset_id else None
            if preview_asset:
                st.image(read_media_asset(APP_DIR, preview_asset), caption="Изображение из медиатеки", use_container_width=True)
            elif edit_media:
                try:
                    st.image(edit_media, caption="Предпросмотр прикреплённого изображения", use_container_width=True)
                except Exception:
                    st.warning("Не удалось загрузить изображение. Проверь ссылку.")

    with tab3:
        st.subheader("🤖 Генерация постов через Gemini AI API")

        try:
            api_key = str(st.secrets.get("GEMINI_API_KEY", "")).strip()
        except Exception:
            api_key = ""
        if api_key:
            st.success("✅ Gemini API Key подключен из Secrets!")
        else:
            api_key = st.text_input("🔑 Введите Ваш Gemini API Key:", type="password", key="gemini_key_input").strip()

        col1, col2 = st.columns(2)
        with col1:
            topic = st.text_input("Тема поста или инфоповод:", placeholder="Например: Запуск новой акции для новых клиентов", key="ai_topic")
            platform = st.selectbox("Платформа:", ["Telegram", "VK", "Google Business Profile", "Яндекс Карты"], key="ai_platform")
        with col2:
            tone = st.selectbox("Тон публикации:", ["Вовлекающий и полезный", "Продающий и убедительный", "Деловой и экспертный"], key="ai_tone")
            include_cta = st.checkbox("Добавить призыв к действию и контакты", value=True, key="ai_cta")

        if st.button("🚀 Сгенерировать пост", type="primary", key="ai_gen_btn"):
            if not topic.strip():
                st.warning("Пожалуйста, укажите тему поста.")
            elif not api_key:
                st.error("Пожалуйста, укажите Gemini API Key.")
            else:
                with st.spinner("Запрос к Google API и генерация текста..."):
                    try:
                        import google.generativeai as genai
                        genai.configure(api_key=api_key)
                        
                        prompt = f"""Ты — профессиональный SMM-копирайтер. Напиши готовый к публикации пост на РУССКОМ языке для {platform}.

Тема поста: {topic}
Тональность: {tone}

ТРЕБОВАНИЯ:
1. Напиши ТОЛЬКО готовый текст поста на русском языке.
2. Используй стильное форматирование, эмодзи и абзацы.
"""
                        if include_cta:
                            prompt += "\nВключи в сам текст естественный призыв к действию и контакты через плейсхолдеры, если это уместно."

                        available_models = []
                        try:
                            for m in genai.list_models():
                                if 'generateContent' in m.supported_generation_methods:
                                    clean_name = m.name.replace("models/", "")
                                    available_models.append(clean_name)
                        except Exception:
                            pass

                        priority_list = [
                            "gemini-2.5-flash",
                            "gemini-2.0-flash",
                            "gemini-1.5-flash-latest",
                            "gemini-1.5-flash",
                            "gemini-1.5-pro",
                            "gemini-pro"
                        ]

                        candidates = [m for m in priority_list if m in available_models] + available_models + priority_list
                        candidates = list(dict.fromkeys(candidates))

                        response = None
                        used_model = None
                        last_error = None

                        for model_name in candidates:
                            try:
                                model = genai.GenerativeModel(model_name)
                                res = model.generate_content(prompt)
                                if res and res.text:
                                    response = res
                                    used_model = model_name
                                    break
                            except Exception as err:
                                last_error = err
                                continue

                        if response and response.text:
                            st.session_state["current_ai_text"] = response.text
                            st.session_state["current_ai_model"] = used_model
                            st.session_state["last_gen_topic"] = topic
                            st.session_state["last_gen_platform"] = platform
                            st.session_state["last_gen_tone"] = tone
                        else:
                            st.error(f"⚠️ Ошибка API: {last_error}")

                    except Exception as e:
                        st.error(f"⚠️ Ошибка подключения к Google API: {e}")

        if "current_ai_text" in st.session_state and st.session_state["current_ai_text"]:
            st.success(f"🎉 Сгенерировано (Использована модель: `{st.session_state.get('current_ai_model', 'Gemini')}`)!")
            
            final_text = st.text_area("Результат:", value=st.session_state["current_ai_text"], height=250, key="ai_result_output")
            st.session_state["current_ai_text"] = final_text

            if st.button("💾 Сохранить пост в Календарь и Базу", type="primary", key="save_ai_post_btn"):
                saved_topic = st.session_state.get("last_gen_topic", "Сгенерированный пост")
                saved_platform = st.session_state.get("last_gen_platform", "Telegram")
                saved_tone = st.session_state.get("last_gen_tone", "🛠 Полезные советы")
                today_str = datetime.date.today().strftime("%Y-%m-%d")

                save_new_post(
                    title=saved_topic,
                    channel=saved_platform,
                    rubric=saved_tone,
                    pub_date=today_str,
                    status="✅ Готов к публикации",
                    content=final_text,
                    hashtags="#smm #контент #продвижение",
                    author="Gemini AI"
                )
                st.balloons()
                st.success("✅ Пост записан в базу данных!")

    # ==========================================
    # TAB 4: AI-ГЕНЕРАЦИЯ ОБЛОЖЕК И ИЛЛЮСТРАЦИЙ
    # ==========================================
    with tab4:
        st.subheader("🎨 Генерация обложек и иллюстраций для постов")
        st.markdown("Создавайте сочные обложки под ваш контент по текстовому описанию.")
        brand_watermark_images = st.checkbox(
            "Добавить эмблему «Уверен и Готов» в правый нижний угол",
            value=False,
            key="brand_watermark_images"
        )
        st.caption("Эмблема добавляется в готовый файл и сохраняется в медиатеку. По умолчанию выключена.")

        img_col1, img_col2 = st.columns([1.1, 0.9])

        with img_col1:
            img_prompt = st.text_area(
                "Опишите картинку (Промпт):", 
                "Опишите главный объект, продукт, услугу или сцену для изображения. Укажите важные детали и желаемый результат.",
                height=110,
                key="img_gen_prompt"
            )

            style_preset = st.selectbox(
                "Стиль изображения:",
                ["Photorealistic (Реалистичное фото)", "Digital Art (Цифровая графика)", "Minimalist (Минимализм)", "3D Render (3D Моделирование)"],
                key="img_style"
            )

            # Выбор объекта / сюжета
            composition_type = st.selectbox(
                "Композиция / Акцент:",
                ["🤖 Автоматически по описанию (рекомендуется)", "🎬 Сюжет с людьми (если нужны по запросу)", "📦 Только предметы / без людей", "🖼 Коллаж / несколько ракурсов"],
                key="composition_type"
            )

            st.info(
                "OpenAI Images и платный Imagen API отключены. Gemini, Leonardo и Canva AI "
                "открываются в браузере: генерация выполняется в вашем аккаунте по доступным лимитам. "
                "AI MEDIA PRO не использует закрытые сессии, не вызывает платные API и не списывает "
                "кредиты автоматически. Готовое изображение можно загрузить обратно в медиатеку."
            )
            gen_method = st.radio(
                "Движок генерации:",
                [
                    "Gemini (бесплатный веб-интерфейс)",
                    "Leonardo.Ai (ежедневные бесплатные кредиты)",
                    "Canva AI (генерация в вашем аккаунте Canva)",
                    "Pollinations (внешний сервис)"
                ],
                key="image_engine_choice"
            )

            approval_nonce = int(st.session_state.get("image_generation_attempt", 0))
            approve_pollinations_call = False
            if gen_method == "Pollinations (внешний сервис)":
                approve_pollinations_call = st.checkbox(
                    "Я разрешаю отправить промпт во внешний сервис Pollinations.",
                    value=False,
                    key=f"approve_pollinations_image_{approval_nonce}"
                )

            if st.button("🖼 Сгенерировать обложку", type="primary", key="start_img_gen"):
                if not img_prompt.strip():
                    st.warning("Сначала опишите изображение.")
                else:
                    # Формируем единый универсальный промпт без обязательного Gemini-запроса.
                    style_tag = style_preset.split(" ")[0]
                    full_prompt = (
                        f"Create an image strictly about this requested subject: {img_prompt.strip()}. "
                        "Make the requested subject the clear main focus. Follow the described industry, "
                        "product, service, setting, objects, and action accurately. Do not replace the "
                        "requested subject with a generic stock-photo scene. Do not add people, faces, "
                        "models, or portraits unless people are explicitly requested in the description. "
                        "If people are requested, show only the roles and approximate number described; "
                        "keep them relevant to the scene and do not turn the image into an unrelated portrait. "
                        f"Composition preference: {composition_type}. "
                        f"Visual style: {style_tag}. Highly detailed, coherent professional commercial visual."
                    )
                    if "Только предметы" in composition_type:
                        full_prompt += " No people, no humans, no faces. Focus on the requested objects and environment."
                    elif "Коллаж" in composition_type:
                        full_prompt += " Clean structured collage, consistent subject, several useful views, balanced layout."
                    elif "Сюжет с людьми" in composition_type:
                        full_prompt += " Include people only when relevant to the written prompt; prioritize the described activity and environment over a close-up portrait."

                    neg_prompt = (
                        "unrequested person, unrelated human face, random portrait, beauty-model close-up, "
                        "generic stock portrait, unrelated subject, distorted anatomy, extra limbs, "
                        "watermark, logo artifacts, gibberish text"
                    )

                    if gen_method in ("OpenAI GPT Image API", "Imagen 3 (Google Gemini API)"):
                        # Hard stop: paid image-generation routes are disabled in this build.
                        st.error("Платная генерация отключена. Запрос к OpenAI/Imagen не отправлялся.")
                    elif gen_method in (
                        "Gemini (бесплатный веб-интерфейс)",
                        "Leonardo.Ai (ежедневные бесплатные кредиты)",
                        "Canva AI (генерация в вашем аккаунте Canva)"
                    ):
                        if gen_method.startswith("Gemini"):
                            provider = "Gemini"
                        elif gen_method.startswith("Leonardo"):
                            provider = "Leonardo.Ai"
                        else:
                            provider = "Canva AI"
                        st.session_state["external_image_prompt"] = full_prompt
                        st.session_state["external_image_provider"] = provider
                        st.session_state["external_image_original_prompt"] = img_prompt.strip()
                        st.success(
                            f"Промпт подготовлен для {provider}. Откройте сервис, выполните генерацию "
                            "в своём аккаунте и загрузите готовое изображение ниже. "
                            "Генерация не запускается автоматически и не расходует лимит без вашего действия."
                        )
                    elif gen_method == "Pollinations (внешний сервис)":
                        if not approve_pollinations_call:
                            st.warning("Запрос не отправлен: требуется разрешение на передачу промпта внешнему сервису.")
                        else:
                            encoded = urllib.parse.quote(full_prompt)
                            encoded_neg = urllib.parse.quote(neg_prompt)
                            pollinations_url = (
                                f"https://image.pollinations.ai/prompt/{encoded}"
                                f"?width=1024&height=1024&nologo=true&negative={encoded_neg}"
                            )
                            try:
                                request = urllib.request.Request(
                                    pollinations_url,
                                    headers={"User-Agent": "AI-MEDIA-PRO/1.0"}
                                )
                                with st.spinner("Pollinations создаёт изображение и передаёт его в медиатеку..."):
                                    with urllib.request.urlopen(request, timeout=120) as response:
                                        image_bytes = response.read()
                                        content_type = response.headers.get_content_type()

                                if not image_bytes:
                                    raise RuntimeError("Pollinations вернула пустой файл.")
                                if content_type not in ("image/png", "image/jpeg", "image/webp", "image/gif"):
                                    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
                                        content_type = "image/png"
                                    elif image_bytes.startswith(b"\xff\xd8\xff"):
                                        content_type = "image/jpeg"
                                    elif image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
                                        content_type = "image/webp"
                                    else:
                                        raise RuntimeError(
                                            f"Сервис вернул не изображение (Content-Type: {content_type})."
                                        )

                                extension = {
                                    "image/png": "png",
                                    "image/jpeg": "jpg",
                                    "image/webp": "webp",
                                    "image/gif": "gif",
                                }[content_type]
                                if st.session_state.get("brand_watermark_images", False):
                                    image_bytes = apply_brand_watermark(image_bytes)
                                image_filename = f"pollinations_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.{extension}"
                                saved_asset = save_asset_bytes(
                                    DB_FILE, APP_DIR, image_bytes,
                                    original_name=image_filename,
                                    mime_type=content_type,
                                    source="Pollinations",
                                    prompt=img_prompt
                                )
                                st.session_state["generated_asset_id"] = saved_asset["id"]
                                st.session_state["last_generated_asset_id"] = saved_asset["id"]
                                st.session_state["generated_img_bytes"] = image_bytes
                                st.session_state["generated_img_url"] = None
                                st.session_state["generated_img_filename"] = image_filename
                                st.session_state["generated_img_provider"] = "Pollinations"
                                st.success("Изображение получено и автоматически сохранено в медиатеку AI MEDIA PRO.")
                            except Exception as e:
                                st.error(f"Ошибка Pollinations: {e}")
                # Все разрешения одноразовые: следующее нажатие запросит подтверждение заново.
                st.session_state["image_generation_attempt"] = approval_nonce + 1

        with img_col2:
            st.markdown("##### 👁 Результат генерации")
            external_provider = st.session_state.get("external_image_provider")
            external_prompt = st.session_state.get("external_image_prompt")
            if external_provider and external_prompt:
                external_urls = {
                    "Gemini": "https://gemini.google.com/app",
                    "Leonardo.Ai": "https://app.leonardo.ai/",
                    "Canva AI": "https://www.canva.com/ai-image-generator/",
                }
                external_url = external_urls.get(external_provider, "https://www.canva.com/")
                st.markdown(f"**Шаг 1.** [Открыть {external_provider}]({external_url})")
                st.caption("Шаг 2. Скопируйте подготовленный промпт и вставьте его в поле запроса сервиса.")
                st.code(external_prompt, language="text")
                st.caption("Шаг 3. После генерации скачайте изображение на устройство и загрузите его сюда. Для Canva генерация выполняется в вашем аккаунте Canva.")
                returned_image = st.file_uploader(
                    f"Изображение, полученное в {external_provider}",
                    type=["png", "jpg", "jpeg", "webp"],
                    key="external_generated_image_upload"
                )
                if st.button("📥 Сохранить результат в медиатеку", key="save_external_generated_image"):
                    if not returned_image:
                        st.warning("Сначала загрузите изображение из сервиса.")
                    else:
                        try:
                            uploaded_bytes = returned_image.getvalue()
                            if st.session_state.get("brand_watermark_images", False):
                                uploaded_bytes = apply_brand_watermark(uploaded_bytes)
                            saved = save_asset_bytes(
                                DB_FILE,
                                APP_DIR,
                                uploaded_bytes,
                                original_name=returned_image.name,
                                mime_type=returned_image.type or "image/png",
                                source=external_provider,
                                prompt=st.session_state.get("external_image_original_prompt", "")
                            )
                            st.session_state["generated_asset_id"] = saved["id"]
                            st.session_state["last_generated_asset_id"] = saved["id"]
                            st.session_state["generated_img_bytes"] = uploaded_bytes
                            st.session_state["generated_img_filename"] = returned_image.name
                            st.session_state["generated_img_provider"] = external_provider
                            st.session_state["generated_img_url"] = None
                            st.success("Изображение сохранено в медиатеку AI MEDIA PRO.")
                        except Exception as exc:
                            st.error(f"Не удалось сохранить изображение: {exc}")
            if st.session_state.get("generated_img_bytes"):
                st.image(
                    st.session_state["generated_img_bytes"],
                    caption=f"Результат: {st.session_state.get('generated_img_provider', 'AI MEDIA PRO')}",
                    use_container_width=True
                )
                st.download_button(
                    "⬇️ Скачать изображение PNG",
                    data=st.session_state["generated_img_bytes"],
                    file_name=st.session_state.get("generated_img_filename", "ai_media_pro_image.png"),
                    mime="image/png",
                    key="download_generated_image"
                )
                st.caption("Скачайте файл на устройство. Для постоянной медиатеки потребуется отдельное хранилище.")
            elif st.session_state.get("generated_img_url"):
                st.image(st.session_state["generated_img_url"], caption="Внешний результат Pollinations", use_container_width=True)
                st.code(st.session_state["generated_img_url"], language="text")
                st.caption("Ссылка на внешний результат; скачайте файл, если хотите сохранить его надолго.")
            else:
                st.info("Выберите движок, задайте описание и запустите генерацию с необходимым подтверждением.")

# ==========================================
# MODULE 3: АРХИВ И БАЗА СОХРАНЕННЫХ ПОСТОВ
# ==========================================
elif menu == "📦 Архив и База Сохраненных Постов":
    st.subheader("📦 Единая База и Архив Сохраненных Постов")
    
    df = get_all_posts()
    
    if df.empty:
        st.warning("База данных пока пуста.")
    else:
        st.dataframe(
            df[['id', 'pub_date', 'channel', 'title', 'rubric', 'status', 'author', 'created_at']],
            use_container_width=True
        )
        
        st.markdown("---")
        st.markdown("#### 📥 Экспорт базы публикаций")
        
        c1, c2 = st.columns(2)
        with c1:
            csv_data = df.to_csv(index=False).encode('utf-8')
            st.download_button(
                label="📄 Скачать базу в CSV",
                data=csv_data,
                file_name=f"smm_posts_export_{datetime.date.today()}.csv",
                mime="text/csv"
            )
        with c2:
            json_data = df.to_json(orient="records", force_ascii=False)
            st.download_button(
                label="📦 Скачать базу в JSON",
                data=json_data,
                file_name=f"smm_posts_export_{datetime.date.today()}.json",
                mime="application/json"
            )

# ==========================================
# MODULE 4: МЕДИАТЕКА И VIDEO ENGINE HANDOFF
# ==========================================
elif menu == "🗂 Медиатека и Video Engine":
    st.subheader("🗂 Единая медиатека AI MEDIA PRO")
    st.caption("Изображения генератора и загруженные файлы доступны редактору публикаций.")

    st.markdown(
        "☁️ **Быстрый доступ:** "
        "[Открыть папку «Скрины» на Яндекс Диске](https://disk.yandex.ru/client/disk/%D0%A1%D0%BA%D1%80%D0%B8%D0%BD%D1%8B) "
        "— оригинальная папка в вашем аккаунте Яндекса."
    )

    # Яндекс Диск: безопасный файловый браузер только для чтения.
    with st.expander("☁️ Яндекс Диск · файловый браузер", expanded=True):
        st.caption(
            "Просмотр папки «Скрины» и её подпапок. Можно искать, сортировать, "
            "предварительно просматривать поддерживаемые файлы и импортировать изображения. "
            "Оригиналы на Яндекс Диске не изменяются."
        )
        try:
            yandex_api_key = str(st.secrets.get("YANDEX_DISK_BRIDGE_API_KEY", "")).strip()
            yandex_bridge_url = str(st.secrets.get(
                "YANDEX_DISK_BRIDGE_URL",
                "https://functions.yandexcloud.net/d4e2o08spvmfn60pl3dg",
            )).strip()
        except Exception:
            yandex_api_key = ""
            yandex_bridge_url = "https://functions.yandexcloud.net/d4e2o08spvmfn60pl3dg"

        if not yandex_api_key:
            st.warning(
                "Для подключения добавьте YANDEX_DISK_BRIDGE_API_KEY в Streamlit Secrets. "
                "Не вставляйте ключ в исходный код или GitHub."
            )
        else:
            if "yandex_disk_path" not in st.session_state:
                st.session_state["yandex_disk_path"] = ""
            current_path = st.session_state["yandex_disk_path"]

            path_col, home_col, parent_col = st.columns([4, 1, 1])
            with path_col:
                st.text_input(
                    "Текущая папка",
                    value="Яндекс Диск / Скрины" + ("/" + current_path if current_path else ""),
                    disabled=True,
                    key="yandex_disk_path_display",
                )
            with home_col:
                if st.button("🏠 Корень", key="yandex_disk_home"):
                    st.session_state["yandex_disk_path"] = ""
                    st.rerun()
            with parent_col:
                if st.button("⬆️ Вверх", key="yandex_disk_parent", disabled=not current_path):
                    st.session_state["yandex_disk_path"] = "/".join(current_path.split("/")[:-1])
                    st.rerun()

            page_size = 100
            offset_key = f"yandex_disk_offset_{current_path or 'root'}"
            if offset_key not in st.session_state:
                st.session_state[offset_key] = 0
            refresh_yandex_files = st.button("🔄 Обновить содержимое папки", key="refresh_yandex_disk_files")
            if refresh_yandex_files:
                st.session_state[offset_key] = 0
            cache_key = "yandex_disk_browser_result"
            cached_path = st.session_state.get("yandex_disk_browser_path")
            if refresh_yandex_files or cached_path != current_path or st.session_state.get(cache_key) is None:
                try:
                    with st.spinner("Читаем содержимое папки на Яндекс Диске..."):
                        st.session_state[cache_key] = list_yandex_disk_files(
                            api_key=yandex_api_key,
                            bridge_url=yandex_bridge_url,
                            path=current_path,
                            offset=int(st.session_state[offset_key]),
                            limit=page_size,
                        )
                    st.session_state["yandex_disk_browser_path"] = current_path
                    st.session_state["yandex_disk_browser_error"] = ""
                except Exception as exc:
                    st.session_state[cache_key] = None
                    st.session_state["yandex_disk_browser_error"] = str(exc)

            browser_result = st.session_state.get(cache_key)
            browser_error = st.session_state.get("yandex_disk_browser_error", "")
            if browser_error:
                st.error(f"Не удалось открыть папку: {browser_error}")
            elif browser_result:
                folders = browser_result.get("folders", [])
                files = browser_result.get("files", [])
                st.caption(
                    f"Папок: {len(folders)} · Файлов: {len(files)} · "
                    f"Элементов всего: {browser_result.get('total', len(folders) + len(files))}"
                )

                if folders:
                    folder_names = [item["name"] for item in folders]
                    selected_folder = st.selectbox(
                        "Открыть подпапку",
                        folder_names,
                        key=f"yandex_folder_choice_{current_path or 'root'}",
                    )
                    if st.button("📂 Открыть папку", key=f"yandex_open_folder_{current_path or 'root'}"):
                        target = next(item["path"] for item in folders if item["name"] == selected_folder)
                        st.session_state["yandex_disk_path"] = target
                        st.session_state[cache_key] = None
                        st.rerun()

                search_col, sort_col = st.columns([2, 1])
                with search_col:
                    search_text = st.text_input("🔎 Поиск в этой папке", key=f"yandex_search_{current_path or 'root'}")
                with sort_col:
                    sort_mode = st.selectbox(
                        "Сортировка",
                        ["Имя А–Я", "Имя Я–А", "Сначала новые", "Сначала старые", "Сначала большие"],
                        key=f"yandex_sort_{current_path or 'root'}",
                    )

                visible_files = [
                    item for item in files
                    if search_text.casefold() in item.get("name", "").casefold()
                ]
                if sort_mode == "Имя А–Я":
                    visible_files.sort(key=lambda item: item.get("name", "").casefold())
                elif sort_mode == "Имя Я–А":
                    visible_files.sort(key=lambda item: item.get("name", "").casefold(), reverse=True)
                elif sort_mode == "Сначала новые":
                    visible_files.sort(key=lambda item: item.get("modified") or "", reverse=True)
                elif sort_mode == "Сначала старые":
                    visible_files.sort(key=lambda item: item.get("modified") or "")
                else:
                    visible_files.sort(key=lambda item: int(item.get("size") or 0), reverse=True)

                if visible_files:
                    rows = []
                    for item in visible_files:
                        size_bytes = int(item.get("size") or 0)
                        rows.append({
                            "Имя файла": item.get("name", ""),
                            "Формат": item.get("type", "не определён"),
                            "Размер": f"{size_bytes / 1024:.1f} КБ" if size_bytes < 1024 * 1024 else f"{size_bytes / (1024 * 1024):.2f} МБ",
                            "Изменён": item.get("modified") or "—",
                        })
                    st.dataframe(rows, use_container_width=True, hide_index=True)
                    file_options = [item["path"] for item in visible_files]
                    selected_file_path = st.selectbox(
                        "Выберите файл для предварительного просмотра",
                        file_options,
                        format_func=lambda value: value.rsplit("/", 1)[-1],
                        key=f"yandex_preview_file_{current_path or 'root'}",
                    )
                    selected_file = next(item for item in visible_files if item["path"] == selected_file_path)
                    preview_col, import_col = st.columns([1, 1])
                    with preview_col:
                        preview_clicked = st.button("👁 Предпросмотр файла", key=f"yandex_preview_{current_path or 'root'}")
                    with import_col:
                        can_import = selected_file.get("type") in {"image/png", "image/jpeg", "image/webp", "image/gif"}
                        import_clicked = st.button(
                            "📥 Импортировать изображение в медиатеку",
                            disabled=not can_import,
                            key=f"yandex_import_{current_path or 'root'}",
                        )
                    if preview_clicked or import_clicked:
                        try:
                            with st.spinner("Получаем файл с Яндекс Диска..."):
                                file_bytes, file_meta = get_file_from_yandex_disk(
                                    selected_file_path,
                                    api_key=yandex_api_key,
                                    bridge_url=yandex_bridge_url,
                                )
                            if preview_clicked:
                                mime = file_meta["content_type"]
                                st.markdown(f"**{file_meta['filename']}** · {len(file_bytes) / 1024:.1f} КБ")
                                if mime in {"image/png", "image/jpeg", "image/webp", "image/gif"}:
                                    st.image(file_bytes, use_container_width=True)
                                elif mime in {"video/mp4", "video/quicktime", "video/x-msvideo"}:
                                    st.video(file_bytes)
                                elif mime == "text/csv":
                                    try:
                                        st.dataframe(pd.read_csv(__import__("io").BytesIO(file_bytes)), use_container_width=True)
                                    except Exception:
                                        st.text(file_bytes.decode("utf-8-sig", errors="replace")[:20000])
                                elif mime in {
                                    "application/vnd.ms-excel",
                                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                }:
                                    try:
                                        workbook_preview = pd.read_excel(__import__("io").BytesIO(file_bytes), nrows=100)
                                        st.dataframe(workbook_preview, use_container_width=True)
                                    except Exception:
                                        st.info("Предпросмотр этой таблицы недоступен в текущей сборке. Используйте скачивание файла.")
                                elif mime in {"text/plain", "application/xml", "text/xml", "application/json"}:
                                    st.code(file_bytes.decode("utf-8-sig", errors="replace")[:30000], language="json" if mime == "application/json" else "xml" if "xml" in mime else "text")
                                else:
                                    st.info("Для этого формата встроенный просмотр недоступен. Файл можно скачать кнопкой ниже.")
                                st.download_button(
                                    "⬇️ Скачать копию файла",
                                    data=file_bytes,
                                    file_name=file_meta["filename"].rsplit("/", 1)[-1],
                                    mime=mime,
                                    key=f"yandex_download_{current_path or 'root'}",
                                )
                            if import_clicked:
                                imported_asset = import_yandex_disk_image(
                                    DB_FILE, APP_DIR, selected_file_path,
                                    api_key=yandex_api_key, bridge_url=yandex_bridge_url,
                                )
                                st.session_state["last_yandex_import_id"] = imported_asset["id"]
                                if imported_asset.get("already_imported"):
                                    st.info(
                                        f"«{imported_asset['original_name']}» уже есть в медиатеке. "
                                        "Повторная копия не создана; связь с файлом на Яндекс Диске обновлена."
                                    )
                                else:
                                    st.success(
                                        f"«{imported_asset['original_name']}» добавлен в графическую медиатеку."
                                    )
                                st.rerun()
                        except Exception as exc:
                            st.error(f"Не удалось обработать файл: {exc}")
                else:
                    st.info("В этой папке нет файлов, соответствующих поиску.")
                page_offset = int(browser_result.get("offset") or 0)
                total_items = int(browser_result.get("total") or 0)
                has_more = bool(browser_result.get("has_more"))
                if total_items > page_size or page_offset > 0:
                    prev_col, page_col, next_col = st.columns([1, 2, 1])
                    with prev_col:
                        if st.button(
                            "⬅️ Предыдущая",
                            key=f"yandex_prev_{current_path or 'root'}",
                            disabled=page_offset <= 0,
                        ):
                            st.session_state[offset_key] = max(0, page_offset - page_size)
                            st.session_state[cache_key] = None
                            st.rerun()
                    with page_col:
                        current_page = page_offset // page_size + 1
                        page_count = max(1, (total_items + page_size - 1) // page_size)
                        st.caption(f"Страница {current_page} из {page_count} · всего элементов: {total_items}")
                    with next_col:
                        if st.button(
                            "Следующая ➡️",
                            key=f"yandex_next_{current_path or 'root'}",
                            disabled=not has_more,
                        ):
                            st.session_state[offset_key] = page_offset + page_size
                            st.session_state[cache_key] = None
                            st.rerun()
            else:
                st.info("Папка «Скрины» пока не содержит элементов.")

    with st.expander("⬆️ Добавить изображения в медиатеку", expanded=True):
        uploads = st.file_uploader(
            "Загрузить PNG, JPG, WEBP или GIF",
            type=["png", "jpg", "jpeg", "webp", "gif"],
            accept_multiple_files=True,
            key="media_library_uploads"
        )
        if st.button("Сохранить загруженные файлы", key="save_media_uploads"):
            if not uploads:
                st.warning("Сначала выберите файлы.")
            else:
                saved_count = 0
                for uploaded in uploads:
                    try:
                        save_asset_bytes(
                            DB_FILE, APP_DIR, uploaded.getvalue(),
                            original_name=uploaded.name,
                            mime_type=uploaded.type or "application/octet-stream",
                            source="Загрузка пользователя"
                        )
                        saved_count += 1
                    except Exception as exc:
                        st.error(f"{uploaded.name}: {exc}")
                if saved_count:
                    st.success(f"В медиатеку добавлено файлов: {saved_count}")
                    st.rerun()

    media_assets = list_media_assets(DB_FILE)
    st.markdown(f"**Файлов в медиатеке: {len(media_assets)}**")

    # Отправка выбранного файла из центральной медиатеки на Яндекс Диск.
    with st.expander("☁️ Загрузить файл из медиатеки на Яндекс Диск", expanded=False):
        try:
            upload_api_key = str(st.secrets.get("YANDEX_DISK_BRIDGE_API_KEY", "")).strip()
            upload_bridge_url = str(st.secrets.get(
                "YANDEX_DISK_BRIDGE_URL",
                "https://functions.yandexcloud.net/d4e2o08spvmfn60pl3dg",
            )).strip()
        except Exception:
            upload_api_key = ""
            upload_bridge_url = "https://functions.yandexcloud.net/d4e2o08spvmfn60pl3dg"

        if not upload_api_key:
            st.warning("Для загрузки добавьте YANDEX_DISK_BRIDGE_API_KEY в Streamlit Secrets. Не публикуйте ключ в коде или GitHub.")
        elif not media_assets:
            st.info("Сначала добавьте файл в медиатеку.")
        else:
            upload_asset_labels = {
                f"{item['original_name']} · {item['size_bytes'] / 1024:.1f} КБ · {item['id'][:8]}": item["id"]
                for item in media_assets
            }
            upload_selected_label = st.selectbox(
                "Выберите файл медиатеки",
                list(upload_asset_labels),
                key="media_library_yandex_upload_asset",
            )
            upload_asset = get_media_asset(DB_FILE, upload_asset_labels[upload_selected_label])
            if upload_asset:
                st.caption(
                    f"Формат: {upload_asset['mime_type']} · "
                    f"Размер: {upload_asset['size_bytes'] / 1024:.1f} КБ"
                )
                upload_target_path = st.text_input(
                    "Имя файла на Яндекс Диске (папка «Скрины»)",
                    value=upload_asset["original_name"],
                    key="media_library_yandex_upload_path",
                    help="Можно указать подпапку, например: Кампания/обложка.png. Подпапка должна уже существовать.",
                )
                upload_overwrite = st.checkbox(
                    "Разрешить перезапись файла с таким именем",
                    value=False,
                    key="media_library_yandex_upload_overwrite",
                )
                st.caption("На Диск отправляется копия. Исходный файл в медиатеке не изменяется и не удаляется.")
                if st.button(
                    "⬆️ Загрузить выбранный файл на Яндекс Диск",
                    type="primary",
                    key="media_library_yandex_upload_submit",
                ):
                    try:
                        upload_bytes = read_media_asset(APP_DIR, upload_asset)
                        with st.spinner("Загружаем копию на Яндекс Диск..."):
                            upload_result = upload_file_to_yandex_disk(
                                upload_bytes,
                                upload_target_path,
                                content_type=upload_asset["mime_type"],
                                api_key=upload_api_key,
                                bridge_url=upload_bridge_url,
                                overwrite=upload_overwrite,
                            )
                        st.success(
                            f"Загружено в «Скрины/{upload_result['path']}» "
                            f"({upload_result['size'] / 1024:.1f} КБ). "
                            f"Яндекс Диск ответил HTTP {upload_result['upload_status']}."
                        )
                    except Exception as exc:
                        st.error(f"Не удалось загрузить файл: {exc}")

    if not media_assets:
        st.info("Пока нет изображений. Создайте обложку в генераторе или загрузите файл выше.")
    else:
        asset_labels = [f"{a['id']} | {a['original_name']}" for a in media_assets]
        selected_labels = st.multiselect(
            "Выберите изображения для передачи в Video Engine Lite 1.0.3",
            asset_labels,
            default=[],
            key="video_handoff_selection"
        )
        if selected_labels:
            selected_ids = [label.split(" | ", 1)[0] for label in selected_labels]
            try:
                handoff_zip = build_video_handoff_zip(DB_FILE, APP_DIR, selected_ids)
                st.download_button(
                    "⬇️ Скачать пакет материалов для Video Engine",
                    data=handoff_zip,
                    file_name="AI_MEDIA_PRO_Video_Engine_Handoff.zip",
                    mime="application/zip",
                    key="download_video_handoff"
                )
                st.caption("В архив входят изображения, manifest.json и инструкция. В v1.0.3 добавьте их штатной кнопкой «Добавить изображение».")
            except Exception as exc:
                st.error(f"Не удалось собрать пакет: {exc}")

        st.markdown("---")
        st.markdown("#### Просмотр медиатеки")
        preview_cols = st.columns(3)
        for index, asset in enumerate(media_assets):
            with preview_cols[index % 3]:
                try:
                    st.image(read_media_asset(APP_DIR, asset), use_container_width=True)
                    st.caption(asset["original_name"])
                    st.caption(f"{asset['source']} · {asset['size_bytes'] // 1024} КБ")
                    external_source = get_external_media_source(DB_FILE, asset["id"])
                    if external_source:
                        st.caption(f"Источник: {external_source['provider']} / {external_source['remote_path']}")
                except Exception as exc:
                    st.warning(f"{asset['original_name']}: {exc}")

# ==========================================
# MODULE 5: ПУБЛИКАЦИИ И РАССЫЛКА
# ==========================================
elif menu == "📣 Публикации и Рассылка":
    from publishing.integrated_ui import render_publications_ui
    render_publications_ui(APP_DIR, DB_FILE, get_all_posts())

# ==========================================
# MODULE 6: ЗМЕЕЛОВ — МОНИТОРИНГ КОНКУРЕНТОВ
# ==========================================
elif menu == "🐍 Змеелов — Мониторинг конкурентов":
    from serp_monitor.business_registry import render_business_registry
    from serp_monitor.direct_api import (
        YandexDirectAPIError,
        YandexDirectClient,
        YandexDirectConfig,
        is_archived_campaign,
    )
    from serp_monitor.reports_api import (
        YandexDirectReportError,
        YandexDirectReportsClient,
    )
    from serp_monitor.store import (
        StorageDiagnosticError,
        list_report_snapshots,
        save_report_snapshot,
        test_report_storage,
    )
    from publishing.store import DatabaseConnectionError, get_database_provider

    st.subheader("🐍 Змеелов — мониторинг конкурентов")
    st.caption("Модуль AI MEDIA PRO для нескольких бизнесов в одном кабинете Яндекс.Директа.")

    try:
        direct_config = YandexDirectConfig.from_env(st.secrets)
    except Exception:
        direct_config = YandexDirectConfig.from_env()
    direct_col, search_col, mode_col = st.columns(3)
    with direct_col:
        st.metric("Заявка на API", "Одобрена")
        st.caption("По подтверждённому статусу в кабинете Яндекса. OAuth-подключение — отдельный шаг.")
    with search_col:
        st.metric("Поисковые позиции", "Не подключены")
        st.caption("Источники мониторинга органической выдачи ещё не подключены.")
    with mode_col:
        st.metric("Режим работы", "С подтверждением")
        st.caption("Чтение доступно постоянно. Изменение названия кампании — только после отдельного подтверждения.")

    if direct_config is None:
        st.warning(
            "Заявка на API одобрена, но OAuth-токен ещё не настроен. "
            "Добавьте YANDEX_DIRECT_TOKEN в Secrets / переменные окружения приложения. "
            "Для агентского доступа дополнительно задайте YANDEX_DIRECT_CLIENT_LOGIN. "
            "Не вставляйте токен в код или сообщения."
        )
    else:
        st.success("OAuth-токен найден в защищённых настройках приложения. Значение токена не отображается.")
        if st.button("Проверить подключение и загрузить кампании", key="zmeelov_check_direct_api"):
            try:
                direct_client = YandexDirectClient(direct_config)
                campaigns = direct_client.get_campaigns()
                st.session_state["zmeelov_direct_campaigns"] = campaigns
                st.success(f"Подключение к API успешно. Получено кампаний: {len(campaigns)}.")
            except YandexDirectAPIError as exc:
                request_note = f" RequestId: {exc.request_id}." if exc.request_id else ""
                st.error(f"Ошибка API Яндекс.Директа: {exc}.{request_note}")
            except Exception:
                st.error("Не удалось выполнить проверку API. Подробности скрыты, чтобы не раскрыть секретные данные.")

    loaded_campaigns = st.session_state.get("zmeelov_direct_campaigns", [])
    if loaded_campaigns:
        st.markdown("#### Кампании из Яндекс.Директа")
        st.dataframe(
            [
                {
                    "ID": item.get("Id", ""),
                    "Название": item.get("Name", ""),
                    "Состояние": item.get("State", ""),
                    "Статус": item.get("Status", ""),
                }
                for item in loaded_campaigns
            ],
            use_container_width=True,
            hide_index=True,
        )
        st.caption("Список получен из API. Изменения выполняются только в отдельном блоке с подтверждением.")

        st.markdown("#### Управление кампанией — Campaigns.update")
        st.caption(
            "Первый безопасный этап: изменение только названия выбранной кампании. "
            "Ставки, бюджеты, стратегии, объявления и общий баланс не затрагиваются."
        )
        archived_campaigns = [
            item for item in loaded_campaigns if is_archived_campaign(item)
        ]
        campaign_name_options = {
            (
                f"{str(item.get('Id', '')).strip()} — "
                f"{str(item.get('Name', '') or 'Без названия').strip()} "
                f"[Состояние: {str(item.get('State') or 'не указано')}; "
                f"статус: {str(item.get('Status') or 'не указан')}]"
            ): item
            for item in loaded_campaigns
            if str(item.get("Id", "")).strip().isdigit()
            and not is_archived_campaign(item)
        }
        if archived_campaigns:
            st.caption(
                f"Архивных кампаний: {len(archived_campaigns)}. "
                "Они остаются в списке выше для анализа, но недоступны для изменений."
            )
        if campaign_name_options:
            selected_update_label = st.selectbox(
                "Кампания для изменения",
                options=list(campaign_name_options.keys()),
                key="zmeelov_update_campaign_name_target",
            )
            selected_update_campaign = campaign_name_options[selected_update_label]
            current_campaign_name = str(selected_update_campaign.get("Name", "") or "")
            proposed_campaign_name = st.text_input(
                "Новое название кампании",
                value=current_campaign_name,
                max_chars=255,
                key=f"zmeelov_update_campaign_name_{selected_update_campaign.get('Id')}",
            )
            name_changed = proposed_campaign_name.strip() != current_campaign_name.strip()
            if name_changed and proposed_campaign_name.strip():
                st.info(
                    f"Предварительный просмотр: «{current_campaign_name}» → "
                    f"«{proposed_campaign_name.strip()}»"
                )
            elif not name_changed:
                st.caption("Введите новое название, чтобы подготовить изменение.")
            update_confirmed = st.checkbox(
                "Подтверждаю изменение названия этой кампании в Яндекс.Директе.",
                key=f"zmeelov_confirm_campaign_name_update_{selected_update_campaign.get('Id')}_{proposed_campaign_name.strip()}",
            )
            if st.button(
                "Подтвердить и отправить Campaigns.update",
                key="zmeelov_apply_campaign_name_update",
                disabled=not (name_changed and proposed_campaign_name.strip() and update_confirmed),
            ):
                try:
                    direct_client = YandexDirectClient(direct_config)
                    update_result = direct_client.update_campaign_name(
                        selected_update_campaign.get("Id"),
                        proposed_campaign_name,
                        confirmed=True,
                        campaign_state=str(selected_update_campaign.get("State") or ""),
                    )
                    refreshed_campaigns = direct_client.get_campaigns()
                    st.session_state["zmeelov_direct_campaigns"] = refreshed_campaigns
                    verified_campaign = next(
                        (
                            item for item in refreshed_campaigns
                            if str(item.get("Id", "")) == str(selected_update_campaign.get("Id", ""))
                        ),
                        None,
                    )
                    if verified_campaign and str(verified_campaign.get("Name", "")).strip() == proposed_campaign_name.strip():
                        st.success(
                            f"Яндекс.Директ подтвердил изменение. Новое название: "
                            f"«{verified_campaign.get('Name')}»."
                        )
                    else:
                        st.warning(
                            "API вернул успешный результат, но повторное чтение пока не подтвердило новое название. "
                            "Проверь кампанию повторно."
                        )
                except YandexDirectAPIError as exc:
                    st.error(f"Яндекс.Директ не применил изменение: {exc}")
                except Exception:
                    st.error("Не удалось выполнить изменение. Подробности скрыты, чтобы не раскрыть секретные данные.")
        else:
            if loaded_campaigns:
                st.warning(
                    "Среди загруженных кампаний нет доступных для изменения: "
                    "все они заархивированы или не имеют корректного ID. "
                    "Архивные кампании доступны только для просмотра."
                )
            else:
                st.caption("Сначала загрузите кампании из Яндекс.Директа.")

    registry_db = os.path.join(APP_DIR, "data", "serp_monitor.sqlite3")

    # Restore/sync the registry before rendering project, site and query controls.
    # Keep manual monitoring available, but make the worker-sync state visible.
    try:
        from serp_monitor.scheduler_registry import sync_scheduler_registry
        registry_sync = sync_scheduler_registry(registry_db)
        registry_status = registry_sync.get("status", "unknown")
        registry_counts = (
            f"Бизнесов: {registry_sync.get('businesses', 0)}, "
            f"сайтов: {registry_sync.get('sites', 0)}, "
            f"поисковых целей: {registry_sync.get('targets', 0)}."
        )
        if registry_status == "not_configured":
            st.warning(
                "Реестр Змеелова пока хранится только локально: DATABASE_URL для Neon "
                "не настроен в приложении. Фоновый worker не получит список сайтов и запросов."
            )
        elif registry_status == "conflict":
            st.warning(
                "Реестр Змеелова изменился одновременно в двух сеансах. "
                "Фоновый планировщик не перезаписывал данные; обновите страницу и проверьте настройки."
            )
        elif registry_status in {"saved", "unchanged", "restored_from_neon", "merged_and_saved"}:
            status_label = {
                "saved": "снимок отправлен в Neon",
                "unchanged": "снимок Neon актуален",
                "restored_from_neon": "настройки восстановлены из Neon",
                "merged_and_saved": "облачный реестр обновлён с сохранением новых локальных целей",
            }[registry_status]
            st.success(f"Фоновый планировщик: {status_label}. {registry_counts}")
        else:
            st.warning(
                f"Синхронизация реестра Змеелова вернула неожиданный статус: {registry_status}."
            )
    except Exception as registry_exc:
        # Never let a background-worker sync problem interrupt manual monitoring.
        st.warning(
            "Не удалось синхронизировать реестр Змеелова с Neon "
            f"({type(registry_exc).__name__}: {registry_exc}). "
            "Ручной мониторинг продолжает работать."
        )

    st.markdown("#### Хранилище истории отчётов")
    try:
        storage_label = "Neon PostgreSQL" if get_database_provider() == "neon_postgresql" else "локальная SQLite"
        st.caption(f"История отчётов сохраняется в: {storage_label}.")
    except Exception:
        st.caption("Хранилище истории отчётов пока не определено.")

    if st.button("Проверить сохранение в БД", key="zmeelov_test_report_storage"):
        try:
            diagnostic = test_report_storage(registry_db)
            provider_name = (
                "Neon PostgreSQL"
                if diagnostic["provider"] == "neon_postgresql"
                else "локальная SQLite"
            )
            st.success(
                f"Тест пройден: {provider_name}; соединение, запись и чтение — успешно. "
                "Тестовая запись удалена."
            )
        except DatabaseConnectionError as exc:
            st.error(str(exc))
        except StorageDiagnosticError as exc:
            st.error(f"Тест хранилища не пройден. {exc}")
        except Exception as exc:
            # Never render exception text or object repr: it may contain connection data.
            st.error(
                f"Тест хранилища не пройден ({type(exc).__name__}). "
                "Этап не определён; подробности подключения скрыты."
            )

    if direct_config is not None:
        st.divider()
        st.markdown("#### Статистика кампаний — Reports API (только чтение)")
        st.caption(
            "Получение показов, кликов, расходов, CTR и средней цены клика. "
            "Запросы не меняют рекламные кампании."
        )

        campaign_options = {"Все кампании": []}
        for campaign in loaded_campaigns:
            campaign_id = str(campaign.get("Id", "")).strip()
            if campaign_id.isdigit():
                campaign_name = str(campaign.get("Name", "") or "").strip()
                campaign_options[f"{campaign_id} — {campaign_name or 'Без названия'}"] = [campaign_id]

        selected_campaign_label = st.selectbox(
            "Кампания для отчёта",
            options=list(campaign_options.keys()),
            key="zmeelov_report_campaign",
        )
        today = datetime.date.today()
        default_period = (today - datetime.timedelta(days=7), today - datetime.timedelta(days=1))
        report_period = st.date_input(
            "Период статистики",
            value=default_period,
            max_value=today,
            key="zmeelov_report_period",
        )
        if isinstance(report_period, (tuple, list)) and len(report_period) == 2:
            report_start, report_end = report_period
        else:
            report_start = report_end = report_period

        pending_params = st.session_state.get("zmeelov_report_pending_params")
        if pending_params:
            st.info(
                "Отчёт поставлен Яндексом в очередь. Для проверки готовности используйте "
                "те же параметры — они сохранены автоматически."
            )
            if st.button("Проверить готовность отчёта", key="zmeelov_report_check"):
                try:
                    reports_client = YandexDirectReportsClient(direct_config)
                    report = reports_client.get_campaign_statistics(**pending_params)
                    if report.is_ready:
                        st.session_state["zmeelov_report_rows"] = list(report.rows)
                        st.session_state["zmeelov_report_pending_params"] = None
                        st.session_state["zmeelov_report_last_period"] = (
                            pending_params["date_from"], pending_params["date_to"]
                        )
                        try:
                            snapshot_id = save_report_snapshot(
                                registry_db,
                                date_from=pending_params["date_from"],
                                date_to=pending_params["date_to"],
                                rows=report.rows,
                                report_name=pending_params["report_name"],
                                campaign_ids=pending_params.get("campaign_ids"),
                                request_id=report.request_id,
                            )
                            st.session_state["zmeelov_last_snapshot_id"] = snapshot_id
                            st.success(
                                f"Отчёт готов: {len(report.rows)} строк. "
                                "Снимок сохранён в истории."
                            )
                        except DatabaseConnectionError as exc:
                            st.success(f"Отчёт готов. Строк получено: {len(report.rows)}.")
                            st.warning(f"История не сохранена: {exc}")
                        except Exception as exc:
                            st.success(f"Отчёт готов. Строк получено: {len(report.rows)}.")
                            st.warning(
                                f"История не сохранена ({type(exc).__name__}). "
                                "Подробности скрыты."
                            )
                    else:
                        retry_note = f" Повторите через {report.retry_in} сек." if report.retry_in else ""
                        queue_note = (
                            f" В очереди отчётов: {report.reports_in_queue}."
                            if report.reports_in_queue is not None else ""
                        )
                        st.info(f"Отчёт ещё формируется.{retry_note}{queue_note}")
                except YandexDirectReportError as exc:
                    request_note = f" RequestId: {exc.request_id}." if exc.request_id else ""
                    st.error(f"Ошибка Reports API: {exc}.{request_note}")
                except Exception:
                    st.error("Не удалось получить отчёт. Подробности скрыты, чтобы не раскрыть секретные данные.")
        else:
            if st.button("Получить статистику", key="zmeelov_report_request"):
                if not report_start or not report_end:
                    st.warning("Выберите начальную и конечную даты.")
                elif report_start > report_end:
                    st.warning("Начальная дата не может быть позже конечной.")
                else:
                    selected_ids = campaign_options[selected_campaign_label]
                    st.session_state["zmeelov_report_rows"] = []
                    st.session_state["zmeelov_report_last_period"] = None
                    report_params = {
                        "date_from": report_start.isoformat(),
                        "date_to": report_end.isoformat(),
                        "campaign_ids": selected_ids or None,
                        "report_name": (
                            f"AI_MEDIA_PRO_Zmeelov_{report_start.isoformat()}_"
                            f"{report_end.isoformat()}_{selected_ids[0] if selected_ids else 'all'}"
                        ),
                    }
                    try:
                        reports_client = YandexDirectReportsClient(direct_config)
                        report = reports_client.get_campaign_statistics(**report_params)
                        if report.is_ready:
                            st.session_state["zmeelov_report_rows"] = list(report.rows)
                            st.session_state["zmeelov_report_last_period"] = (
                                report_params["date_from"], report_params["date_to"]
                            )
                            try:
                                snapshot_id = save_report_snapshot(
                                    registry_db,
                                    date_from=report_params["date_from"],
                                    date_to=report_params["date_to"],
                                    rows=report.rows,
                                    report_name=report_params["report_name"],
                                    campaign_ids=report_params.get("campaign_ids"),
                                    request_id=report.request_id,
                                )
                                st.session_state["zmeelov_last_snapshot_id"] = snapshot_id
                                st.success(
                                    f"Отчёт получен: {len(report.rows)} строк. "
                                    "Снимок сохранён в истории."
                                )
                            except DatabaseConnectionError as exc:
                                st.success(f"Отчёт получен. Строк: {len(report.rows)}.")
                                st.warning(f"История не сохранена: {exc}")
                            except Exception as exc:
                                st.success(f"Отчёт получен. Строк: {len(report.rows)}.")
                                st.warning(
                                    f"История не сохранена ({type(exc).__name__}). "
                                    "Подробности скрыты."
                                )
                        else:
                            st.session_state["zmeelov_report_pending_params"] = report_params
                            retry_note = f" Повторите через {report.retry_in} сек." if report.retry_in else ""
                            queue_note = (
                                f" В очереди отчётов: {report.reports_in_queue}."
                                if report.reports_in_queue is not None else ""
                            )
                            st.info(f"Отчёт поставлен в очередь.{retry_note}{queue_note}")
                    except YandexDirectReportError as exc:
                        request_note = f" RequestId: {exc.request_id}." if exc.request_id else ""
                        st.error(f"Ошибка Reports API: {exc}.{request_note}")
                    except Exception:
                        st.error("Не удалось получить отчёт. Подробности скрыты, чтобы не раскрыть секретные данные.")

        report_rows = st.session_state.get("zmeelov_report_rows", [])
        if report_rows:
            st.dataframe(pd.DataFrame(report_rows), use_container_width=True, hide_index=True)
            last_period = st.session_state.get("zmeelov_report_last_period")
            if last_period:
                st.caption(f"Период последнего отчёта: {last_period[0]} — {last_period[1]}.")
        elif not pending_params:
            st.caption("Статистика появится здесь после первого успешного запроса.")

        try:
            recent_snapshots = list_report_snapshots(registry_db, limit=10)
            if recent_snapshots:
                st.markdown("#### История отчётов")
                st.dataframe(
                    [
                        {
                            "Период": f"{item['date_from']} — {item['date_to']}",
                            "Название": item["report_name"],
                            "Кампаний": ", ".join(item.get("campaign_ids") or []) or "Все",
                            "Строк": item["rows_count"],
                            "Дата сохранения": item["created_at"],
                        }
                        for item in recent_snapshots
                    ],
                    use_container_width=True,
                    hide_index=True,
                )
        except Exception:
            st.warning("Не удалось прочитать историю отчётов из хранилища.")

    if direct_config is not None:
        st.divider()
        st.markdown("#### Поисковые фразы и конверсии — Reports API (только чтение)")
        st.caption(
            "Фактические запросы, по которым пользователи увидели объявления, "
            "с кликами, расходами и доступными данными Яндекс Метрики. "
            "Это не список добавленных ключевых фраз."
        )
        goal_ids_text = st.text_input(
            "ID целей Яндекс Метрики (необязательно, через запятую)",
            value=st.session_state.get("zmeelov_goal_ids_text", ""),
            key="zmeelov_goal_ids_input",
            help="Если оставить пустым, запрашиваются общие показатели конверсий. "
                 "Для детализации укажите до 10 числовых ID целей из Яндекс Метрики.",
        )
        st.session_state["zmeelov_goal_ids_text"] = goal_ids_text

        query_pending = st.session_state.get("zmeelov_query_pending_params")
        if query_pending:
            st.info(
                "Отчёт поисковых фраз поставлен Яндексом в очередь. "
                "Параметры запроса сохранены; проверяйте готовность теми же параметрами."
            )
            if st.button("Проверить готовность отчёта поисковых фраз", key="zmeelov_query_report_check"):
                try:
                    query_client = YandexDirectReportsClient(direct_config)
                    query_report = query_client.get_search_query_statistics(**query_pending)
                    if query_report.is_ready:
                        st.session_state["zmeelov_query_report_rows"] = list(query_report.rows)
                        st.session_state["zmeelov_query_pending_params"] = None
                        try:
                            query_snapshot = save_report_snapshot(
                                registry_db,
                                date_from=query_pending["date_from"],
                                date_to=query_pending["date_to"],
                                rows=query_report.rows,
                                report_name=query_pending["report_name"],
                                campaign_ids=query_pending.get("campaign_ids"),
                                request_id=query_report.request_id,
                            )
                            st.session_state["zmeelov_query_snapshot_id"] = query_snapshot
                            st.success(
                                f"Отчёт готов: {len(query_report.rows)} строк. "
                                "История сохранена в Neon/SQLite."
                            )
                        except Exception as exc:
                            st.success(f"Отчёт готов: {len(query_report.rows)} строк.")
                            st.warning(
                                f"Не удалось сохранить историю ({type(exc).__name__}). "
                                "Сами полученные строки доступны на экране."
                            )
                    else:
                        retry_note = f" Повторите через {query_report.retry_in} сек." if query_report.retry_in else ""
                        st.info(f"Отчёт ещё формируется.{retry_note}")
                except YandexDirectReportError as exc:
                    request_note = f" RequestId: {exc.request_id}." if exc.request_id else ""
                    st.error(f"Ошибка Reports API: {exc}.{request_note}")
                except Exception:
                    st.error("Не удалось проверить отчёт. Подробности скрыты.")
        else:
            if st.button("Собрать поисковые фразы и конверсии", key="zmeelov_search_query_request"):
                if not report_start or not report_end or report_start > report_end:
                    st.warning("Проверьте начальную и конечную даты периода.")
                else:
                    clean_goal_ids = [
                        value.strip() for value in goal_ids_text.split(",") if value.strip()
                    ]
                    selected_ids = campaign_options[selected_campaign_label]
                    query_params = {
                        "date_from": report_start.isoformat(),
                        "date_to": report_end.isoformat(),
                        "campaign_ids": selected_ids or None,
                        "goal_ids": clean_goal_ids or None,
                        "report_name": (
                            f"AI_MEDIA_PRO_Zmeelov_SearchQueries_{report_start.isoformat()}_"
                            f"{report_end.isoformat()}_"
                            f"{'_'.join(str(item) for item in selected_ids) if selected_ids else 'all'}"
                        ),
                    }
                    try:
                        query_client = YandexDirectReportsClient(direct_config)
                        query_report = query_client.get_search_query_statistics(**query_params)
                        if query_report.is_ready:
                            st.session_state["zmeelov_query_report_rows"] = list(query_report.rows)
                            try:
                                query_snapshot = save_report_snapshot(
                                    registry_db,
                                    date_from=query_params["date_from"],
                                    date_to=query_params["date_to"],
                                    rows=query_report.rows,
                                    report_name=query_params["report_name"],
                                    campaign_ids=query_params.get("campaign_ids"),
                                    request_id=query_report.request_id,
                                )
                                st.session_state["zmeelov_query_snapshot_id"] = query_snapshot
                                st.success(
                                    f"Получено поисковых фраз: {len(query_report.rows)}. "
                                    "Снимок сохранён в истории."
                                )
                            except Exception as exc:
                                st.success(f"Получено поисковых фраз: {len(query_report.rows)}.")
                                st.warning(
                                    f"История не сохранена ({type(exc).__name__}). "
                                    "Результат остаётся доступен на экране."
                                )
                        else:
                            st.session_state["zmeelov_query_pending_params"] = query_params
                            retry_note = f" Повторите через {query_report.retry_in} сек." if query_report.retry_in else ""
                            st.info(f"Отчёт поставлен в очередь.{retry_note}")
                    except YandexDirectReportError as exc:
                        request_note = f" RequestId: {exc.request_id}." if exc.request_id else ""
                        st.error(f"Ошибка Reports API: {exc}.{request_note}")
                    except ValueError as exc:
                        st.warning(str(exc))
                    except Exception:
                        st.error("Не удалось получить поисковые фразы. Подробности скрыты.")

        query_rows = st.session_state.get("zmeelov_query_report_rows", [])
        if query_rows:
            query_frame = pd.DataFrame(query_rows)
            st.dataframe(query_frame, use_container_width=True, hide_index=True)
            if len(query_rows) >= 100000:
                st.warning(
                    "Достигнут предел одной страницы отчёта (100 000 строк). "
                    "Полнота выборки не гарантирована — сузьте период или выберите отдельную кампанию."
                )
            st.caption(
                "Показатели конверсий поступают из Яндекс Метрики. "
                "Если цели не связаны с рекламным аккаунтом или не настроены, "
                "поля конверсий могут быть пустыми."
            )
        elif not query_pending:
            st.caption("Поисковые фразы и конверсии появятся здесь после первого успешного запроса.")

    render_business_registry(st, registry_db, campaigns=loaded_campaigns)
    from serp_monitor.query_registry import render_query_registry
    render_query_registry(st, registry_db)
    from serp_monitor.competitor_monitor import render_competitor_monitor
    render_competitor_monitor(st, registry_db)
    from serp_monitor.site_auditor import render_site_audit
    render_site_audit(st, registry_db)
    from serp_monitor.seo_specialist import render_seo_specialist
    render_seo_specialist(st, registry_db)
    from serp_monitor.analytics_adapter import render_ai_dispatcher_analytics
    render_ai_dispatcher_analytics(st, registry_db)

    from serp_monitor.scheduler_ui import render_scheduler_reports, render_scheduler_notifications
    render_scheduler_reports(st, registry_db)
    render_scheduler_notifications(st, registry_db)

    st.markdown("#### Принцип учёта общего рекламного счёта")
    st.markdown(
        "- Все кампании оплачиваются из одного баланса Яндекс.Директа.\n"
        "- В AI MEDIA PRO кампании сопоставляются с отдельными бизнесами.\n"
        "- Расходы и результаты будут показываться отдельно по привязанным кампаниям, "
        "при этом общий расход останется виден на уровне кабинета.\n"
        "- Новые бизнесы можно добавлять в реестр без создания нового рекламного аккаунта."
    )
    st.info(
        "Список кампаний и статистика через Reports API доступны только для чтения. "
        "Реестр конкурентной разведки хранит органические и рекламные наблюдения; автоматический SERP-источник подключается отдельно. "
        "Модуль не меняет объявления, ставки, бюджеты и баланс рекламного кабинета."
    )

# ==========================================
# MODULE 7: НАСТРОЙКИ И ИНСТРУКЦИЯ
# ==========================================
elif menu == "⚙️ Настройки и Инструкция":
    st.subheader("⚙ Управление и Инструкция")
    st.markdown("""
    Приложение работает на единой базе данных **SQLite (`smm_planner.db`)**.
    
    Для изображений доступны внешние веб-интерфейсы Gemini и Leonardo.Ai. AI MEDIA PRO подготавливает промпт, а пользователь самостоятельно выполняет генерацию в своём аккаунте и загружает результат обратно в медиатеку. Бесплатные лимиты и доступность определяются самим сервисом.

    Pollinations остаётся отдельным внешним маршрутом с подтверждением отправки промпта. Платные API OpenAI Images и Imagen заблокированы и не вызываются.

    GEMINI_API_KEY используется только для существующей генерации текста Gemini. Он не используется для генерации изображений.
    """)
