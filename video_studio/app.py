# -*- coding: utf-8 -*-
"""AI MEDIA PRO Video Studio — isolated browser editor MVP.

Does not import or modify Video Engine Lite, SMM Planner Pro or media_library.py.
"""
from __future__ import annotations

import hashlib
import re
import tempfile
from pathlib import Path

import streamlit as st
from PIL import Image

APP_VERSION = "0.1.0"
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
VIDEO_TYPES = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}
AUDIO_TYPES = {".mp3", ".wav", ".m4a", ".aac", ".ogg"}
FORMATS = {
    "Вертикальный 9:16 — HD": (720, 1280),
    "Вертикальный 9:16 — Full HD": (1080, 1920),
    "Горизонтальный 16:9 — HD": (1280, 720),
    "Горизонтальный 16:9 — Full HD": (1920, 1080),
    "Квадрат 1:1 — HD": (720, 720),
    "Квадрат 1:1 — Full HD": (1080, 1080),
}

st.set_page_config(page_title="AI MEDIA PRO — Video Studio", page_icon="🎬", layout="wide")
st.markdown("""
<style>
.stApp {background:linear-gradient(145deg,#07101f,#10213b 58%,#17132f);color:#f3f6ff}
[data-testid="stHeader"]{background:transparent}
.stApp p,.stApp label,.stApp [data-testid="stMarkdown"],.stApp [data-testid="stWidgetLabel"]{color:#eef3ff}
.stApp input,.stApp textarea,.stApp [data-baseweb="select"]>div{background:#192a43!important;color:#fff!important}
.stApp [data-testid="stFileUploader"] section{background:#172840!important;border:1px dashed #7da7d5}
.stApp div[data-testid="stAlert"]{background:#eaf2ff!important;color:#17365d!important}
.stApp div[data-testid="stAlert"] *{color:#17365d!important}
div.stButton>button,div.stDownloadButton>button{border-radius:10px;font-weight:650}
</style>
""", unsafe_allow_html=True)

from render import probe_duration, render_timeline

def safe_stem(name: str) -> str:
    return re.sub(r"[^A-Za-zА-Яа-я0-9._-]+", "_", Path(name).stem)[:50] or "clip"

def save_upload(upload, folder: Path) -> dict:
    data = upload.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    ext = Path(upload.name).suffix.lower()
    target = folder / f"{digest[:16]}{ext}"
    if not target.exists():
        target.write_bytes(data)
    kind = "image" if ext in IMAGE_TYPES else "video" if ext in VIDEO_TYPES else "audio"
    return {"name": upload.name, "path": target, "kind": kind, "sha": digest}

st.title("🎬 AI MEDIA PRO — VIDEO STUDIO")
st.caption(f"Изолированный монтажный модуль · версия {APP_VERSION}")
st.info("Новый редактор работает отдельно. Он не меняет SMM Planner Pro, медиатеку или Video Engine Lite.")

if "studio_tmp" not in st.session_state:
    st.session_state.studio_tmp = tempfile.TemporaryDirectory(prefix="amp_studio_uploads_")
upload_root = Path(st.session_state.studio_tmp.name)

st.header("1. Добавить материалы")
uploads = st.file_uploader(
    "Добавь клипы Canva, другие видео, GIF или фотографии",
    type=sorted({x.lstrip(".") for x in IMAGE_TYPES | VIDEO_TYPES}),
    accept_multiple_files=True,
    help="MP4, MOV, MKV, WEBM, GIF, PNG, JPG и WEBP. Файлы используются только в текущем сеансе.",
    key="studio_uploads",
)
if uploads:
    current = st.session_state.get("studio_clips", [])
    known = {x["sha"] for x in current}
    for upload in uploads:
        item = save_upload(upload, upload_root)
        if item["kind"] != "audio" and item["sha"] not in known:
            duration = probe_duration(item["path"])
            current.append({**item, "start": 0.0, "end": duration, "duration": duration,
                            "order": len(current) + 1})
            known.add(item["sha"])
    st.session_state.studio_clips = current

clips = st.session_state.get("studio_clips", [])
if not clips:
    st.warning("Пока нет материалов. Добавь один или несколько файлов выше.")
else:
    st.header("2. Монтажная линия")
    st.caption("Порядок клипов задаётся номерами. Для видео можно выбрать начало и конец фрагмента.")
    for idx, clip in enumerate(clips):
        with st.expander(f"{idx + 1}. {clip['name']} · {clip['duration']:.1f} сек.", expanded=False):
            a, b, c = st.columns([2, 2, 1])
            with a:
                new_order = st.number_input("Позиция", min_value=1, max_value=len(clips),
                                            value=idx + 1, step=1, key=f"order_{clip['sha']}")
            with b:
                st.caption("Тип: " + ("GIF / изображение" if clip["kind"] == "image" else "видеоклип"))
                st.caption(f"Размер файла: {Path(clip['path']).stat().st_size / 1024 / 1024:.1f} МБ")
            with c:
                if st.button("Удалить", key=f"remove_{clip['sha']}"):
                    st.session_state.studio_clips = [x for x in clips if x["sha"] != clip["sha"]]
                    st.rerun()
            if clip["kind"] == "video":
                max_start = max(0.0, clip["duration"] - 0.2)
                start = st.slider("Начало фрагмента, сек.", 0.0, max_start,
                                  min(float(clip["start"]), max_start), 0.1, key=f"start_{clip['sha']}")
                end = st.slider("Конец фрагмента, сек.", min(clip["duration"], start + 0.2),
                                clip["duration"], max(float(clip["end"]), start + 0.2),
                                0.1, key=f"end_{clip['sha']}")
                clip["start"], clip["end"] = start, end
            clip["order"] = int(new_order)
    # Stable deterministic ordering; ties preserve original sequence.
    clips = sorted(enumerate(clips), key=lambda pair: (int(pair[1].get("order", pair[0]+1)), pair[0]))
    st.session_state.studio_clips = [x[1] for x in clips]
    clips = st.session_state.studio_clips
    st.caption("Порядок в текущей сборке: " + " → ".join(x["name"] for x in clips))

    st.header("3. Переходы, звук и формат")
    left, right = st.columns(2)
    with left:
        fmt = st.selectbox("Формат кадра", list(FORMATS), index=0)
        fps = st.selectbox("Частота кадров", [24, 25, 30], index=0)
        transition = st.select_slider("Переход через затемнение", options=[0.0, 0.3, 0.5, 0.8, 1.0], value=0.5)
    with right:
        crf_label = st.selectbox("Качество", ["Высокое", "Стандартное", "Экономное"], index=1)
        crf = {"Высокое": 19, "Стандартное": 23, "Экономное": 27}[crf_label]
        audio_upload = st.file_uploader("Музыка / аудио (необязательно)", type=["mp3","wav","m4a","aac","ogg"], key="studio_music")
        music_volume = st.slider("Громкость музыки", 0.0, 1.5, 0.25, 0.05)
    st.caption("Переходы MVP — плавное затемнение каждого клипа. Перекрёстное растворение и эффекты добавим следующим этапом.")
    if st.button("🎞️ СОБРАТЬ MP4", type="primary", use_container_width=True):
        try:
            music_path = None
            if audio_upload:
                music_item = save_upload(audio_upload, upload_root)
                music_path = music_item["path"]
            output_dir = Path(tempfile.mkdtemp(prefix="amp_studio_export_"))
            output_path = output_dir / "AI_MEDIA_PRO_VIDEO_STUDIO.mp4"
            with st.spinner("Собираю монтаж и проверяю MP4. Это может занять несколько минут…"):
                render_timeline(clips, output_path, FORMATS[fmt], fps, float(transition),
                                music_path, float(music_volume), crf)
            if not output_path.exists() or output_path.stat().st_size < 1024:
                raise RuntimeError("Выходной MP4 не прошёл проверку размера.")
            st.session_state.studio_output = output_path.read_bytes()
            st.success(f"Готово: {output_path.stat().st_size / 1024 / 1024:.2f} МБ")
        except Exception as exc:
            st.error(f"Не удалось собрать видео: {exc}")

if st.session_state.get("studio_output"):
    st.header("4. Готовый ролик")
    video_data = st.session_state.studio_output
    st.video(video_data)
    st.download_button("⬇️ Скачать готовый MP4", data=video_data,
                       file_name="AI_MEDIA_PRO_VIDEO_STUDIO.mp4",
                       mime="video/mp4", use_container_width=True)

with st.expander("Ограничения первой версии"):
    st.markdown("""
- Это первый монтажный MVP: видео, GIF и изображения собираются в один MP4.
- Переход — плавное затемнение; полноценные перекрёстные переходы добавим после проверки.
- Файлы хранятся во временной папке сеанса. После перезапуска Streamlit Cloud они могут исчезнуть.
- Не загружаем файлы в медиатеку автоматически.
- Нет прямого API Canva: MP4 экспортируется из Canva и загружается сюда вручную.
- Никаких платных API и автоматической публикации.
""")
