# -*- coding: utf-8 -*-
"""AI MEDIA PRO Video Studio — isolated multi-track editor."""
from __future__ import annotations

import hashlib
import html
import re
import tempfile
from pathlib import Path

import streamlit as st
from streamlit_sortables import sort_items

from render import audio_waveform, probe_duration, render_timeline

APP_VERSION = "0.4.0"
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
.timeline-row{display:flex;align-items:center;gap:8px;margin:7px 0}
.timeline-label{width:38px;min-width:38px;color:#cbd5e1;font-weight:700;font-size:12px}
.timeline-track{position:relative;flex:1;height:32px;background:#0b1525;border:1px solid #334155;border-radius:6px;overflow:hidden}
.timeline-clip{position:absolute;top:3px;height:24px;border-radius:4px;padding:4px 6px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;color:white;font-size:11px;box-sizing:border-box}
.timeline-scale{display:flex;justify-content:space-between;color:#94a3b8;font-size:10px;margin-left:46px}
</style>
""", unsafe_allow_html=True)

st.title("🎬 AI MEDIA PRO — VIDEO STUDIO")
st.caption(f"Многодорожечный монтажный редактор · версия {APP_VERSION}")
st.info("Изолированный модуль. SMM Planner Pro, медиатека и Video Engine Lite не изменяются.")

if "studio_tmp" not in st.session_state:
    st.session_state.studio_tmp = tempfile.TemporaryDirectory(prefix="amp_studio_uploads_")
if "studio_clips" not in st.session_state:
    st.session_state.studio_clips = []
if "studio_audio" not in st.session_state:
    st.session_state.studio_audio = []
upload_root = Path(st.session_state.studio_tmp.name)


def save_upload(upload) -> tuple[Path, str, str]:
    data = upload.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    ext = Path(upload.name).suffix.lower()
    target = upload_root / f"{digest[:16]}{ext}"
    if not target.exists():
        target.write_bytes(data)
    kind = "image" if ext in IMAGE_TYPES else "video" if ext in VIDEO_TYPES else "audio"
    return target, digest, kind


def timeline_html(clips: list[dict], audio: list[dict]) -> str:
    end_points = [
        float(x["timeline_start"]) + float(x["end"]) - float(x["start"])
        for x in clips + audio
    ]
    total = max(end_points + [1.0])
    rows = []
    colors = {"V1": "#2463a6", "V2": "#7651a8", "A1": "#92712c", "A2": "#2d806b"}
    for lane in ("V1", "V2", "A1", "A2"):
        items = [x for x in clips + audio if x.get("track") == lane]
        bars = []
        for item in items:
            start = float(item["timeline_start"])
            duration = float(item["end"]) - float(item["start"])
            left = max(0, start / total * 100)
            width = max(1.0, duration / total * 100)
            label = html.escape(item["name"])
            bars.append(
                f'<div class="timeline-clip" title="{label}" '
                f'style="left:{left:.3f}%;width:{min(width,100-left):.3f}%;background:{colors[lane]}">{label}</div>'
            )
        rows.append(
            f'<div class="timeline-row"><div class="timeline-label">{lane}</div>'
            f'<div class="timeline-track">{"".join(bars)}</div></div>'
        )
    scale = '<div class="timeline-scale"><span>0 сек.</span><span>25%</span><span>50%</span><span>75%</span><span>' + f'{total:.1f} сек.</span></div>'
    return '<div style="padding:10px;background:#101d30;border:1px solid #334155;border-radius:10px">' + "".join(rows) + scale + '</div>'


st.header("1. Материалы")
video_uploads = st.file_uploader(
    "Видео, GIF и изображения",
    type=sorted(x.lstrip(".") for x in IMAGE_TYPES | VIDEO_TYPES),
    accept_multiple_files=True, key="studio_visual_uploads",
)
if video_uploads:
    known = {x["sha"] for x in st.session_state.studio_clips}
    for upload in video_uploads:
        path, digest, kind = save_upload(upload)
        if digest in known:
            continue
        duration = probe_duration(path)
        v1_end = max(
            [float(x["timeline_start"]) + float(x["end"]) - float(x["start"])
             for x in st.session_state.studio_clips if x["track"] == "V1"] + [0.0]
        )
        st.session_state.studio_clips.append({
            "name": upload.name, "path": str(path), "sha": digest, "kind": kind,
            "start": 0.0, "end": duration, "source_duration": duration, "timeline_start": v1_end,
            "track": "V1", "effect": "Затемнение", "overlay_scale": 0.35,
            "overlay_x": 50.0, "overlay_y": 50.0, "overlay_opacity": 1.0,
            "keep_source_audio": True, "source_volume": 0.8,
        })
        known.add(digest)

audio_uploads = st.file_uploader(
    "Музыка и звуковые эффекты",
    type=sorted(x.lstrip(".") for x in AUDIO_TYPES),
    accept_multiple_files=True, key="studio_audio_uploads",
)
if audio_uploads:
    known_audio = {x["sha"] for x in st.session_state.studio_audio}
    for upload in audio_uploads:
        path, digest, _ = save_upload(upload)
        if digest in known_audio:
            continue
        duration = probe_duration(path)
        a1_end = max(
            [float(x["timeline_start"]) + float(x["end"]) - float(x["start"])
             for x in st.session_state.studio_audio if x["track"] == "A1"] + [0.0]
        )
        st.session_state.studio_audio.append({
            "name": upload.name, "path": str(path), "sha": digest, "kind": "audio",
            "start": 0.0, "end": duration, "timeline_start": a1_end,
            "track": "A1", "volume": 0.8, "fade_in": 0.5, "fade_out": 0.5,
        })
        known_audio.add(digest)

clips = st.session_state.studio_clips
audio = st.session_state.studio_audio

st.header("2. Монтажная шкала")
if clips or audio:
    st.subheader("Перетаскивание фрагментов между дорожками")
    st.caption("Перетаскивай карточки внутри дорожки для изменения порядка или между дорожками V1/V2/A1/A2. После изменения порядок дорожки автоматически перестраивается с учётом длительности клипов.")
    by_token = {}
    lane_specs = [("V1", clips), ("V2", clips), ("A1", audio), ("A2", audio)]
    lane_payload = []
    for lane, collection in lane_specs:
        labels = []
        for item in collection:
            if item.get("track") == lane:
                token = f"{lane}:{item['sha']}"
                by_token[token] = item
                labels.append(f"{token}::{item['name']}")
        lane_payload.append({"header": lane, "items": labels})
    membership_key = hashlib.sha1("|".join(sorted(by_token)).encode("utf-8")).hexdigest()[:12]
    sorted_payload = sort_items(
        lane_payload, multi_containers=True, direction="horizontal",
        key=f"video_studio_timeline_sortable_{membership_key}",
        custom_style="""
        .sortable-component {background:#0d192b;border:1px solid #334155;border-radius:10px;padding:8px}
        .sortable-container {background:#14243a;border-radius:8px;min-width:150px}
        .sortable-container-header {color:#eaf2ff;font-weight:700}
        .sortable-item {background:#315f91;color:#fff;border-radius:6px;padding:8px;margin:4px;cursor:grab}
        """
    )
    if sorted_payload:
        new_assignments = {}
        for lane_data in sorted_payload:
            lane = lane_data.get("header", "")
            for label in lane_data.get("items", []):
                token = label.split("::", 1)[0]
                if token in by_token:
                    new_assignments[token] = (lane, label)
        changed = False
        for lane_data in sorted_payload:
            lane = lane_data.get("header", "")
            cursor = 0.0
            for label in lane_data.get("items", []):
                token = label.split("::", 1)[0]
                item = by_token.get(token)
                if item is None:
                    continue
                duration = max(0.1, float(item["end"]) - float(item["start"]))
                if item.get("track") != lane or abs(float(item.get("timeline_start", 0.0)) - cursor) > 0.001:
                    changed = True
                item["track"] = lane
                item["timeline_start"] = cursor
                cursor += duration
        if changed:
            st.rerun()

if not clips and not audio:
    st.warning("Загрузи видео или изображение, чтобы начать монтаж.")
else:
    st.markdown(timeline_html(clips, audio), unsafe_allow_html=True)
    st.caption("V1 — основной видеоряд · V2 — наложения · A1/A2 — отдельные аудиодорожки. Порядок и дорожку можно менять перетаскиванием; точное время и обрезка настраиваются в параметрах фрагмента.")
    if clips:
        st.subheader("Видеофрагменты")
        for idx, clip in enumerate(list(clips)):
            with st.expander(f"{idx+1}. {clip['name']} · {clip['track']}", expanded=False):
                col1, col2, col3 = st.columns(3)
                with col1:
                    clip["track"] = st.selectbox("Дорожка", ["V1", "V2"],
                        index=["V1", "V2"].index(clip.get("track", "V1")), key=f"vtrack_{clip['sha']}")
                    clip["timeline_start"] = st.number_input("Позиция на таймлайне, сек.",
                        min_value=0.0, max_value=86400.0, value=float(clip["timeline_start"]),
                        step=0.1, key=f"vpos_{clip['sha']}")
                with col2:
                    max_start = max(0.0, float(clip["end"]) - 0.2)
                    clip["start"] = st.number_input("Начало исходника, сек.", min_value=0.0,
                        max_value=max_start, value=min(float(clip["start"]), max_start),
                        step=0.1, key=f"vin_{clip['sha']}")
                    clip["end"] = st.number_input("Конец исходника, сек.",
                        min_value=float(clip["start"]) + 0.2,
                        max_value=max(float(clip.get("source_duration", probe_duration(Path(clip["path"])))),
                                      float(clip["start"]) + 0.2),
                        value=max(float(clip["end"]), float(clip["start"]) + 0.2),
                        step=0.1, key=f"vout_{clip['sha']}")
                with col3:
                    clip["effect"] = st.selectbox("Эффект перехода",
                        ["Затемнение", "Вспышка", "Размытие", "Без эффекта"],
                        index=["Затемнение", "Вспышка", "Размытие", "Без эффекта"].index(clip.get("effect", "Затемнение")),
                        key=f"veffect_{clip['sha']}")
                    if clip["track"] == "V2":
                        clip["overlay_scale"] = st.slider("Размер наложения V2", 0.10, 1.0,
                            float(clip.get("overlay_scale", 0.35)), 0.05, key=f"vscale_{clip['sha']}")
                        clip["overlay_opacity"] = st.slider("Прозрачность V2", 0.05, 1.0,
                            float(clip.get("overlay_opacity", 1.0)), 0.05, key=f"vopacity_{clip['sha']}")
                        pos_col1, pos_col2 = st.columns(2)
                        with pos_col1:
                            clip["overlay_x"] = st.slider("Положение по горизонтали", 0.0, 100.0,
                                float(clip.get("overlay_x", 50.0)), 1.0, key=f"vx_{clip['sha']}")
                        with pos_col2:
                            clip["overlay_y"] = st.slider("Положение по вертикали", 0.0, 100.0,
                                float(clip.get("overlay_y", 50.0)), 1.0, key=f"vy_{clip['sha']}")
                    if clip["kind"] == "video":
                        clip["keep_source_audio"] = st.checkbox("Сохранить звук исходного видео",
                            value=bool(clip.get("keep_source_audio", True)), key=f"vsourceaudio_{clip['sha']}")
                        clip["source_volume"] = st.slider("Громкость звука исходного видео", 0.0, 2.0,
                            float(clip.get("source_volume", 0.8)), 0.05, key=f"vsourcevol_{clip['sha']}")
                        if st.checkbox("Показать волну исходного звука", key=f"vwave_{clip['sha']}"):
                            try:
                                wave = audio_waveform(Path(clip["path"]), float(clip["start"]),
                                    float(clip["end"]) - float(clip["start"]))
                                st.line_chart({"Амплитуда": wave}, height=110)
                            except Exception as wave_error:
                                st.warning(f"Не удалось прочитать звуковую дорожку: {wave_error}")
                    st.caption(f"{Path(clip['path']).stat().st_size/1024/1024:.1f} МБ")
                    if st.button("Удалить фрагмент", key=f"vdel_{clip['sha']}"):
                        st.session_state.studio_clips = [x for x in clips if x["sha"] != clip["sha"]]
                        st.rerun()
    if audio:
        st.subheader("Аудиофрагменты")
        for idx, item in enumerate(list(audio)):
            with st.expander(f"{idx+1}. {item['name']} · {item['track']}", expanded=False):
                col1, col2, col3 = st.columns(3)
                with col1:
                    item["track"] = st.selectbox("Аудиодорожка", ["A1", "A2"],
                        index=["A1", "A2"].index(item.get("track", "A1")), key=f"atrack_{item['sha']}")
                    item["timeline_start"] = st.number_input("Позиция на таймлайне, сек.",
                        min_value=0.0, max_value=86400.0, value=float(item["timeline_start"]),
                        step=0.1, key=f"apos_{item['sha']}")
                with col2:
                    item["start"] = st.number_input("Начало аудио, сек.", min_value=0.0,
                        max_value=max(0.0, float(item["end"])-0.05), value=float(item["start"]),
                        step=0.1, key=f"ain_{item['sha']}")
                    item["end"] = st.number_input("Конец аудио, сек.",
                        min_value=float(item["start"])+0.05,
                        max_value=max(probe_duration(Path(item["path"])), float(item["start"])+0.05),
                        value=max(float(item["end"]), float(item["start"])+0.05),
                        step=0.1, key=f"aout_{item['sha']}")
                with col3:
                    item["volume"] = st.slider("Громкость", 0.0, 2.0,
                        min(2.0, float(item.get("volume", 0.8))), 0.05, key=f"avol_{item['sha']}")
                    item["fade_in"] = st.slider("Плавное нарастание, сек.", 0.0, 3.0,
                        min(3.0, float(item.get("fade_in", 0.5))), 0.1, key=f"afin_{item['sha']}")
                    item["fade_out"] = st.slider("Плавное затухание, сек.", 0.0, 3.0,
                        min(3.0, float(item.get("fade_out", 0.5))), 0.1, key=f"afout_{item['sha']}")
                    if st.checkbox("Показать звуковую волну", key=f"awave_{item['sha']}"):
                        try:
                            wave = audio_waveform(Path(item["path"]), float(item["start"]),
                                float(item["end"]) - float(item["start"]))
                            st.line_chart({"Амплитуда": wave}, height=110)
                        except Exception as wave_error:
                            st.warning(f"Не удалось построить волну: {wave_error}")
                    if st.button("Удалить аудио", key=f"adel_{item['sha']}"):
                        st.session_state.studio_audio = [x for x in audio if x["sha"] != item["sha"]]
                        st.rerun()

st.header("3. Переходы и экспорт")
left, right = st.columns(2)
with left:
    fmt = st.selectbox("Формат кадра", list(FORMATS), index=0)
    fps = st.selectbox("Частота кадров", [24, 25, 30], index=0)
    transition = st.select_slider("Длительность эффекта перехода", options=[0.0, 0.2, 0.3, 0.5, 0.8, 1.0], value=0.5)
with right:
    quality = st.selectbox("Качество MP4", ["Высокое", "Стандартное", "Экономное"], index=1)
    crf = {"Высокое": 19, "Стандартное": 23, "Экономное": 27}[quality]
    st.caption("Эффекты и дорожки обрабатываются при экспорте через FFmpeg. Если у исходного видео есть звуковая дорожка и включено её сохранение, звук автоматически подмешивается с заданной громкостью.")

if st.button("🎞️ СОБРАТЬ MP4", type="primary", use_container_width=True, disabled=not clips):
    try:
        output_dir = Path(tempfile.mkdtemp(prefix="amp_studio_export_"))
        output_path = output_dir / "AI_MEDIA_PRO_VIDEO_STUDIO.mp4"
        with st.spinner("Собираю видеодорожки V1/V2 и аудио A1/A2…"):
            render_timeline(clips, audio, output_path, FORMATS[fmt], fps, float(transition), crf)
        if not output_path.exists() or output_path.stat().st_size < 1024:
            raise RuntimeError("Выходной MP4 не прошёл проверку размера.")
        st.session_state.studio_output = output_path.read_bytes()
        st.success(f"MP4 готов: {output_path.stat().st_size/1024/1024:.2f} МБ")
    except Exception as exc:
        st.error(f"Не удалось собрать видео: {exc}")

if st.session_state.get("studio_output"):
    st.header("4. Предпросмотр и скачивание")
    video_data = st.session_state.studio_output
    st.video(video_data)
    st.download_button("⬇️ Скачать готовый MP4", data=video_data,
        file_name="AI_MEDIA_PRO_VIDEO_STUDIO.mp4", mime="video/mp4", use_container_width=True)

with st.expander("Что уже предусмотрено и ограничения этого этапа"):
    st.markdown("""
- V1 — основной видеоряд; V2 — дополнительный слой/наложения.
- A1 и A2 — отдельные аудиодорожки с индивидуальной громкостью.
- Вставки располагаются по времени; обрезка задаётся точками входа и выхода.
- Полоса отображает фактическое положение и длительность фрагментов.
- Перетаскивание карточек меняет порядок фрагментов и позволяет переносить их между V1/V2/A1/A2; точное время по-прежнему задаётся числовыми полями.
- Волновая форма аудио и свободное перетаскивание клипа по временной позиции — следующий этап.
- Переходы применяются при рендеринге; это пока не покадровый realtime-предпросмотр.
- Звук исходных видеоклипов можно оставить или отключить; громкость регулируется отдельно для каждого клипа.
- Файлы хранятся во временном сеансе Streamlit Cloud. Скачивай готовый MP4.
- Нет прямого Canva API, платных API или автоматической публикации.
""")
