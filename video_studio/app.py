# -*- coding: utf-8 -*-
"""AI MEDIA PRO Video Studio — isolated multi-track editor."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import uuid
from pathlib import Path

STUDIO_DIR = Path(__file__).resolve().parent
REPO_ROOT = STUDIO_DIR.parent
if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import streamlit as st

from render import audio_waveform, probe_duration, render_timeline
from timeline_component import timeline_editor
from timeline_constraints import find_nearest_video_slot, video_lane_overlaps
from media_library_streamlit import render_yandex_disk_picker

APP_VERSION = "1.4.5"
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
VIDEO_TYPES = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm"}
AUDIO_TYPES = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
# V1 framing is selectable: fill the chosen format or preserve the complete source frame.
# Formats currently enabled in the deployed Yandex Disk Bridge.
BRIDGE_VIDEO_TYPES = {".mp4", ".mov", ".avi"}
FORMATS = {
    # Instagram first: recommended Full HD Reels/Stories is the default.
    "Instagram Reels / Stories — 9:16 — Full HD (1080×1920)": (1080, 1920),
    "Instagram Reels / Stories — 9:16 — HD (720×1280)": (720, 1280),
    "Instagram Reels / Stories — 9:16 — 4K UHD (2160×3840)": (2160, 3840),
    "Instagram лента — 4:5 — Full HD (1080×1350)": (1080, 1350),
    "Instagram лента — 4:5 — HD (864×1080)": (864, 1080),
    "Горизонтальный — 16:9 — Full HD (1920×1080)": (1920, 1080),
    "Горизонтальный — 16:9 — HD (1280×720)": (1280, 720),
    "Горизонтальный — 16:9 — 4K UHD (3840×2160)": (3840, 2160),
    "Квадрат — 1:1 — Full HD (1080×1080)": (1080, 1080),
    "Квадрат — 1:1 — HD (720×720)": (720, 720),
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
[data-testid="stVideo"]{width:100%!important;max-width:100%!important}
[data-testid="stVideo"] video{width:100%!important;max-width:100%!important;max-height:78vh!important;height:auto!important;min-height:0!important;object-fit:contain!important}
.timeline-scale{display:flex;justify-content:space-between;color:#94a3b8;font-size:10px;margin-left:46px}

/* Readable, touch-friendly controls and a genuinely visible preview */
div.stButton>button,div.stDownloadButton>button{
  min-height:2.7rem!important;
  padding:.58rem 1rem!important;
  font-size:1rem!important;
  line-height:1.25!important;
  border-radius:9px!important;
}
[data-testid="stFileUploader"] section{
  min-height:5.5rem!important;
  padding:.85rem 1rem!important;
  gap:.5rem!important;
}
[data-testid="stFileUploader"] button{
  min-height:2.35rem!important;
  padding:.42rem .8rem!important;
  font-size:.95rem!important;
}
[data-testid="stExpander"] details summary{
  padding:.75rem 1rem!important;
  min-height:2.8rem!important;
  font-size:1rem!important;
}
[data-testid="stExpander"] details>div{
  padding:.9rem 1rem 1rem!important;
}
[data-testid="stHorizontalBlock"]{gap:1rem!important}
[data-testid="stVerticalBlock"]{gap:.85rem!important}
.stApp input,.stApp textarea,[data-baseweb="select"]>div{
  min-height:2.65rem!important;
  font-size:1rem!important;
}
[data-testid="stSlider"]{padding-top:.3rem!important;padding-bottom:.3rem!important}

</style>
""", unsafe_allow_html=True)

st.title("🎬 AI MEDIA PRO — VIDEO STUDIO")
st.caption(f"Многодорожечный монтажный редактор · версия {APP_VERSION}")
st.info("Модуль Video Studio в составе AI MEDIA PRO. Использует общую медиатеку; исходные файлы на Яндекс.Диске не изменяются.")

if "studio_tmp" not in st.session_state:
    st.session_state.studio_tmp = tempfile.TemporaryDirectory(prefix="amp_studio_uploads_")
if "studio_clips" not in st.session_state:
    st.session_state.studio_clips = []
if "studio_audio" not in st.session_state:
    st.session_state.studio_audio = []
if "studio_seen_visual_uploads" not in st.session_state:
    st.session_state.studio_seen_visual_uploads = set()
if "studio_seen_audio_uploads" not in st.session_state:
    st.session_state.studio_seen_audio_uploads = set()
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


with st.expander("1. Материалы — видео, изображения, музыка и звуковые эффекты", expanded=True):
    disk_items = render_yandex_disk_picker(
        key_prefix="video_studio",
        allowed_extensions=IMAGE_TYPES | BRIDGE_VIDEO_TYPES | AUDIO_TYPES,
        wrap_expander=False,
        enable_folder_navigation=True,
    )
    for item in disk_items:
        ext = Path(item["filename"]).suffix.lower()
        digest = hashlib.sha256(item["data"]).hexdigest()
        target = upload_root / f"{digest[:16]}{ext}"
        if not target.exists():
            target.write_bytes(item["data"])
        if ext in IMAGE_TYPES | VIDEO_TYPES:
            known = st.session_state.studio_seen_visual_uploads
            if digest not in known:
                kind = "image" if ext in IMAGE_TYPES else "video"
                duration = probe_duration(target)
                v1_end = max(
                    [float(x["timeline_start"]) + float(x["end"]) - float(x["start"])
                     for x in st.session_state.studio_clips if x["track"] == "V1"] + [0.0]
                )
                st.session_state.studio_clips.append({
                    "name": item["filename"], "path": str(target), "sha": digest,
                    "uid": uuid.uuid4().hex, "kind": kind,
                    "start": 0.0, "end": duration,
                    "source_duration": 86400.0 if kind == "image" and ext != ".gif" else duration,
                    "timeline_start": v1_end, "track": "V1",
                    "fade_in": 0.5, "fade_out": 0.5, "overlay_scale": 0.35,
                    "overlay_x": 50.0, "overlay_y": 50.0, "overlay_opacity": 1.0,
                    "keep_source_audio": True, "source_volume": 0.8,
                })
                known.add(digest)
                st.session_state.studio_seen_visual_uploads = known
        elif ext in AUDIO_TYPES:
            known_audio = st.session_state.studio_seen_audio_uploads
            if digest not in known_audio:
                duration = probe_duration(target)
                a1_end = max(
                    [float(x["timeline_start"]) + float(x["end"]) - float(x["start"])
                     for x in st.session_state.studio_audio if x["track"] == "A1"] + [0.0]
                )
                st.session_state.studio_audio.append({
                    "name": item["filename"], "path": str(target), "sha": digest,
                    "uid": uuid.uuid4().hex, "kind": "audio",
                    "start": 0.0, "end": duration, "source_duration": duration,
                    "timeline_start": a1_end, "track": "A1",
                    "volume": 0.8, "fade_in": 0.5, "fade_out": 0.5,
                })
                known_audio.add(digest)
                st.session_state.studio_seen_audio_uploads = known_audio

    video_uploads = st.file_uploader(
        "Видео, GIF и изображения",
        type=sorted(x.lstrip(".") for x in IMAGE_TYPES | VIDEO_TYPES),
        accept_multiple_files=True, key="studio_visual_uploads",
    )
    if video_uploads:
        known = st.session_state.studio_seen_visual_uploads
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
                "name": upload.name, "path": str(path), "sha": digest, "uid": uuid.uuid4().hex, "kind": kind,
                "start": 0.0, "end": duration,
                "source_duration": 86400.0 if kind == "image" and path.suffix.lower() != ".gif" else duration,
                "timeline_start": v1_end,
                "track": "V1", "fade_in": 0.5, "fade_out": 0.5, "overlay_scale": 0.35,
                "overlay_x": 50.0, "overlay_y": 50.0, "overlay_opacity": 1.0,
                "keep_source_audio": True, "source_volume": 0.8,
            })
            known.add(digest)
            st.session_state.studio_seen_visual_uploads = known

    audio_uploads = st.file_uploader(
        "Музыка и звуковые эффекты",
        type=sorted(x.lstrip(".") for x in AUDIO_TYPES),
        accept_multiple_files=True, key="studio_audio_uploads",
    )
    if audio_uploads:
        known_audio = st.session_state.studio_seen_audio_uploads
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
                "name": upload.name, "path": str(path), "sha": digest, "uid": uuid.uuid4().hex, "kind": "audio",
                "start": 0.0, "end": duration, "source_duration": duration, "timeline_start": a1_end,
                "track": "A1", "volume": 0.8, "fade_in": 0.5, "fade_out": 0.5,
            })
            known_audio.add(digest)
            st.session_state.studio_seen_audio_uploads = known_audio

clips = st.session_state.studio_clips
audio = st.session_state.studio_audio
# Each timeline instance has its own identity, even when several clips use the same source file.
for _item in clips + audio:
    if not _item.get("uid"):
        _item["uid"] = uuid.uuid4().hex
    if _item.get("kind") == "image" and Path(_item["path"]).suffix.lower() != ".gif":
        _item["source_duration"] = max(86400.0, float(_item.get("source_duration", 0.0)))

st.header("2. Монтажная шкала")
if clips or audio:
    st.subheader("Монтажная шкала — тяни за края для обрезки, ПКМ для удаления и разрезания")
    timeline_items = []
    item_lookup = {}
    for item in clips:
        item_id = "v:" + item["uid"]
        item_lookup[item_id] = item
        timeline_items.append({
            "id": item_id, "name": item["name"], "track": item["track"],
            "timeline_start": float(item["timeline_start"]),
            "duration": max(0.1, float(item["end"]) - float(item["start"])),
            "source_start": float(item["start"]), "source_end": float(item["end"]),
            "source_duration": float(item.get("source_duration", item["end"])),
            "extendable": item.get("kind") == "image" and Path(item["path"]).suffix.lower() != ".gif",
        })
    for item in audio:
        item_id = "a:" + item["uid"]
        item_lookup[item_id] = item
        timeline_items.append({
            "id": item_id, "name": item["name"], "track": item["track"],
            "timeline_start": float(item["timeline_start"]),
            "duration": max(0.1, float(item["end"]) - float(item["start"])),
            "source_start": float(item["start"]), "source_end": float(item["end"]),
            "source_duration": float(item.get("source_duration", item["end"])),
            "extendable": item.get("kind") == "image" and Path(item["path"]).suffix.lower() != ".gif",
        })
    timeline_result = timeline_editor(
        timeline_items,
        playhead=float(st.session_state.get("studio_playhead", 0.0)),
        selected_id=st.session_state.get("studio_selected_id"),
        clipboard_id=st.session_state.get("studio_clipboard_id"),
    )
    if timeline_result.selected is not None:
        st.session_state.studio_selected_id = str(timeline_result.selected)
    if timeline_result.playhead is not None:
        st.session_state.studio_playhead = max(0.0, float(timeline_result.playhead))

    # Reliable Python-side controls for clip actions. These avoid depending on
    # frontend trigger delivery for essential edit operations.
    selected_action_id = st.session_state.get("studio_selected_id")
    action_cols = st.columns(4)
    with action_cols[0]:
        copy_clicked = st.button(
            "Копировать", key="studio_action_copy",
            disabled=not selected_action_id,
        )
    with action_cols[1]:
        paste_clicked = st.button(
            "Вставить", key="studio_action_paste",
            disabled=not st.session_state.get("studio_clipboard"),
        )
    with action_cols[2]:
        duplicate_clicked = st.button(
            "Дублировать", key="studio_action_duplicate",
            disabled=not selected_action_id,
        )
    with action_cols[3]:
        delete_clicked = st.button(
            "Удалить", key="studio_action_delete",
            disabled=not selected_action_id,
        )

    # Prefer the exact clip ID emitted by the timeline/context menu. The toolbar
    # selection is only a fallback because it may lag one Streamlit rerun.
    copied_id = timeline_result.copied or (selected_action_id if copy_clicked else None)
    if copied_id:
        copied_item = item_lookup.get(str(copied_id))
        if copied_item is not None:
            st.session_state.studio_clipboard = dict(copied_item)
            st.session_state.studio_clipboard_is_video = str(copied_id).startswith("v:")
            st.session_state.studio_clipboard_id = str(copied_id)
            st.toast("Клип скопирован. Нажми Ctrl+V для вставки.")
            st.rerun()

    pasted_action = (
        {"timeline_start": float(st.session_state.get("studio_playhead", 0.0))}
        if paste_clicked else timeline_result.pasted
    )
    if pasted_action:
        clipboard = st.session_state.get("studio_clipboard")
        if clipboard:
            pasted_item = dict(clipboard)
            pasted_item["uid"] = uuid.uuid4().hex
            desired_start = max(0.0, float(pasted_action.get("timeline_start", st.session_state.get("studio_playhead", 0.0))))
            duration = max(0.1, float(pasted_item["end"]) - float(pasted_item["start"]))
            if st.session_state.get("studio_clipboard_is_video", False):
                lane = pasted_item.get("track", "V1")
                timeline_end = max(desired_start + duration + 300.0,
                    max([float(x["timeline_start"]) + float(x["end"]) - float(x["start"]) for x in clips] + [0.0]) + duration + 10.0)
                slot = find_nearest_video_slot(clips, pasted_item["uid"], lane, desired_start, duration, timeline_end)
                if slot is None:
                    st.warning("На видеодорожке нет свободного места для вставки.")
                else:
                    pasted_item["timeline_start"] = slot
                    st.session_state.studio_clips.append(pasted_item)
                    st.session_state.studio_selected_id = "v:" + pasted_item["uid"]
                    st.toast("Копия вставлена на видеодорожку")
                    st.rerun()
            else:
                pasted_item["timeline_start"] = desired_start
                st.session_state.studio_audio.append(pasted_item)
                st.session_state.studio_selected_id = "a:" + pasted_item["uid"]
                st.toast("Копия вставлена на аудиодорожку")
                st.rerun()

    duplicated_id = selected_action_id if duplicate_clicked else timeline_result.duplicated
    if duplicated_id:
        original = item_lookup.get(str(duplicated_id))
        if original is not None:
            duplicate = dict(original)
            duplicate["uid"] = uuid.uuid4().hex
            duration = max(0.1, float(duplicate["end"]) - float(duplicate["start"]))
            desired_start = float(original["timeline_start"]) + duration
            if str(duplicated_id).startswith("v:"):
                lane = duplicate.get("track", "V1")
                timeline_end = max(desired_start + duration + 300.0,
                    max([float(x["timeline_start"]) + float(x["end"]) - float(x["start"]) for x in clips] + [0.0]) + duration + 10.0)
                slot = find_nearest_video_slot(clips, duplicate["uid"], lane, desired_start, duration, timeline_end)
                if slot is None:
                    st.warning("На видеодорожке нет свободного места для дубликата.")
                else:
                    duplicate["timeline_start"] = slot
                    st.session_state.studio_clips.append(duplicate)
                    st.session_state.studio_selected_id = "v:" + duplicate["uid"]
                    st.toast("Дубликат создан")
                    st.rerun()
            else:
                duplicate["timeline_start"] = desired_start
                st.session_state.studio_audio.append(duplicate)
                st.session_state.studio_selected_id = "a:" + duplicate["uid"]
                st.toast("Дубликат создан")
                st.rerun()

    deleted_id = selected_action_id if delete_clicked else timeline_result.deleted
    if deleted_id:
        deleted_item = item_lookup.get(str(deleted_id))
        if deleted_item is not None:
            if str(deleted_id).startswith("v:"):
                remaining_clips = [x for x in clips if x["uid"] != deleted_item["uid"]]
                st.session_state.studio_clips = remaining_clips
                # A source is considered imported only while at least one of its
                # timeline instances exists. This allows re-adding a removed clip
                # from the Yandex Disk picker or the local uploader.
                st.session_state.studio_seen_visual_uploads = {
                    str(x.get("sha")) for x in remaining_clips if x.get("sha")
                }
            else:
                remaining_audio = [x for x in audio if x["uid"] != deleted_item["uid"]]
                st.session_state.studio_audio = remaining_audio
                st.session_state.studio_seen_audio_uploads = {
                    str(x.get("sha")) for x in remaining_audio if x.get("sha")
                }
            if st.session_state.get("studio_selected_id") == str(deleted_id):
                st.session_state.studio_selected_id = None
            st.rerun()

    split_action = timeline_result.split
    if split_action:
        split_item = item_lookup.get(str(split_action.get("id", "")))
        split_time = float(split_action.get("time", 0.0))
        if split_item is not None:
            clip_start = float(split_item["timeline_start"])
            clip_end = clip_start + float(split_item["end"]) - float(split_item["start"])
            source_cut = float(split_item["start"]) + split_time - clip_start
            if clip_start + 0.1 < split_time < clip_end - 0.1:
                left_part = dict(split_item)
                right_part = dict(split_item)
                left_part["end"] = source_cut
                right_part["start"] = source_cut
                right_part["timeline_start"] = split_time
                right_part["uid"] = str(split_item["uid"]) + "-split-" + uuid.uuid4().hex[:8]
                if str(split_action.get("id", "")).startswith("v:"):
                    st.session_state.studio_clips = [
                        part for part in clips if part["uid"] != split_item["uid"]
                    ] + [left_part, right_part]
                else:
                    st.session_state.studio_audio = [
                        part for part in audio if part["uid"] != split_item["uid"]
                    ] + [left_part, right_part]
                st.session_state.studio_playhead = split_time
                st.toast("Фрагмент разделён в позиции курсора")
                st.rerun()
    trimmed_positions = timeline_result.trimmed or []
    trim_applied = False
    for trim in trimmed_positions:
        item = item_lookup.get(trim.get("id"))
        if item is None:
            continue
        new_in = max(0.0, float(trim.get("start", item["start"])))
        new_out = min(float(item.get("source_duration", item["end"])), max(new_in + 0.2, float(trim.get("end", item["end"]))))
        new_timeline = max(0.0, float(trim.get("timeline_start", item["timeline_start"])))
        item["start"], item["end"], item["timeline_start"] = new_in, new_out, new_timeline
        is_video = str(trim.get("id", "")).startswith("v:")
        prefix = "v" if is_video else "a"
        st.session_state[prefix + "in_" + item["uid"]] = new_in
        st.session_state[prefix + "out_" + item["uid"]] = new_out
        st.session_state[prefix + "pos_" + item["uid"]] = new_timeline
        trim_applied = True
    if trim_applied:
        st.rerun()
    moved_positions = timeline_result.moved or []
    moved = False
    for position in moved_positions:
        item = item_lookup.get(position.get("id"))
        if item is None:
            continue
        new_start = max(0.0, float(position.get("timeline_start", item["timeline_start"])))
        new_track = position.get("track", item["track"])
        valid_tracks = {"V1", "V2"} if item in clips else {"A1", "A2"}
        if new_track not in valid_tracks:
            new_track = item["track"]
        if item in clips and video_lane_overlaps(
            clips, item["uid"], new_track, new_start,
            max(0.1, float(item["end"]) - float(item["start"])),
        ):
            st.warning(f"Перемещение «{item['name']}» отменено: на дорожке {new_track} уже есть фрагмент в этом интервале.")
            continue
        if abs(float(item["timeline_start"]) - new_start) > 0.005 or item["track"] != new_track:
            item["timeline_start"] = new_start
            item["track"] = new_track
            is_video = item in clips
            widget_key = ("vpos_" if is_video else "apos_") + item["uid"]
            track_widget_key = ("vtrack_" if is_video else "atrack_") + item["uid"]
            st.session_state[widget_key] = new_start
            st.session_state[track_widget_key] = new_track
            moved = True
    if moved:
        st.toast("Положение фрагмента на таймлайне обновлено")
        st.rerun()
    st.caption("V1 — основной видеоряд · V2 — наложения · A1/A2 — звук. Перетаскивай видео по вертикали между V1/V2, аудио — между A1/A2. Видеофрагменты на одной дорожке не накладываются: при перетаскивании редактор ограничивает их ближайшим свободным местом. V1 и V2 могут идти одновременно; аудио на A1/A2 может накладываться для сведения. Экспорт MP4 учитывает обе координаты.")
if not clips and not audio:
    st.warning("Загрузи видео или изображение, чтобы начать монтаж.")
else:
    if clips:
        st.subheader("Видеофрагменты")
        for idx, clip in enumerate(list(clips)):
            with st.expander(f"{idx+1}. {clip['name']} · {clip['track']}", expanded=False):
                st.caption("Обрезка мышью: потяни за левый или правый край клипа. ПКМ по клипу — разрезать в позиции курсора или удалить.")
                col1, col2, col3 = st.columns(3)
                with col1:
                    old_track = clip.get("track", "V1")
                    selected_track = st.selectbox("Дорожка (резервное управление)", ["V1", "V2"],
                        index=["V1", "V2"].index(old_track), key=f"vtrack_{clip['uid']}")
                    if selected_track != old_track:
                        clip["track"] = selected_track
                        st.rerun()
                    clip["track"] = selected_track
                    clip["timeline_start"] = st.number_input("Позиция на таймлайне, сек.",
                        min_value=0.0, max_value=86400.0, value=float(clip["timeline_start"]),
                        step=0.1, key=f"vpos_{clip['uid']}")
                with col2:
                    max_start = max(0.0, float(clip["end"]) - 0.2)
                    clip["start"] = st.number_input("Начало исходника, сек.", min_value=0.0,
                        max_value=max_start, value=min(float(clip["start"]), max_start),
                        step=0.1, key=f"vin_{clip['uid']}")
                    clip["end"] = st.number_input("Конец исходника, сек.",
                        min_value=float(clip["start"]) + 0.2,
                        max_value=max(float(clip.get("source_duration", probe_duration(Path(clip["path"])))),
                                      float(clip["start"]) + 0.2),
                        value=max(float(clip["end"]), float(clip["start"]) + 0.2),
                        step=0.1, key=f"vout_{clip['uid']}")
                with col3:
                    if clip["track"] == "V2":
                        st.caption("Положение, размер и прозрачность V2 настраиваются в отдельном блоке над предпросмотром.")
                    if clip["kind"] == "video":
                        clip["keep_source_audio"] = st.checkbox("Сохранить звук исходного видео",
                            value=bool(clip.get("keep_source_audio", True)), key=f"vsourceaudio_{clip['uid']}")
                        clip["source_volume"] = st.slider("Громкость звука исходного видео", 0.0, 2.0,
                            float(clip.get("source_volume", 0.8)), 0.05, key=f"vsourcevol_{clip['uid']}")
                        if st.checkbox("Показать волну исходного звука", key=f"vwave_{clip['uid']}"):
                            try:
                                wave = audio_waveform(Path(clip["path"]), float(clip["start"]),
                                    float(clip["end"]) - float(clip["start"]))
                                st.line_chart({"Амплитуда": wave}, height=110)
                            except Exception as wave_error:
                                st.warning(f"Не удалось прочитать звуковую дорожку: {wave_error}")
                    st.caption(f"{Path(clip['path']).stat().st_size/1024/1024:.1f} МБ")
                    if st.button("Удалить фрагмент", key=f"vdel_{clip['uid']}"):
                        st.session_state.studio_clips = [x for x in clips if x["uid"] != clip["uid"]]
                        st.rerun()
    if audio:
        st.subheader("Аудиофрагменты")
        for idx, item in enumerate(list(audio)):
            with st.expander(f"{idx+1}. {item['name']} · {item['track']}", expanded=False):
                st.caption("Обрезка мышью: потяни за левый или правый край аудиофрагмента. ПКМ — разрезать в позиции курсора или удалить.")
                col1, col2, col3 = st.columns(3)
                with col1:
                    item["track"] = st.selectbox("Аудиодорожка", ["A1", "A2"],
                        index=["A1", "A2"].index(item.get("track", "A1")), key=f"atrack_{item['uid']}")
                    item["timeline_start"] = st.number_input("Позиция на таймлайне, сек.",
                        min_value=0.0, max_value=86400.0, value=float(item["timeline_start"]),
                        step=0.1, key=f"apos_{item['uid']}")
                with col2:
                    item["start"] = st.number_input("Начало аудио, сек.", min_value=0.0,
                        max_value=max(0.0, float(item["end"])-0.05), value=float(item["start"]),
                        step=0.1, key=f"ain_{item['uid']}")
                    item["end"] = st.number_input("Конец аудио, сек.",
                        min_value=float(item["start"])+0.05,
                        max_value=max(probe_duration(Path(item["path"])), float(item["start"])+0.05),
                        value=max(float(item["end"]), float(item["start"])+0.05),
                        step=0.1, key=f"aout_{item['uid']}")
                with col3:
                    item["volume"] = st.slider("Громкость", 0.0, 2.0,
                        min(2.0, float(item.get("volume", 0.8))), 0.05, key=f"avol_{item['uid']}")
                    if st.checkbox("Показать звуковую волну", key=f"awave_{item['uid']}"):
                        try:
                            wave = audio_waveform(Path(item["path"]), float(item["start"]),
                                float(item["end"]) - float(item["start"]))
                            st.line_chart({"Амплитуда": wave}, height=110)
                        except Exception as wave_error:
                            st.warning(f"Не удалось построить волну: {wave_error}")
                    if st.button("Удалить аудио", key=f"adel_{item['uid']}"):
                        st.session_state.studio_audio = [x for x in audio if x["uid"] != item["uid"]]
                        st.rerun()

with st.expander("3. Плавное появление и затухание — настройки клипов", expanded=False):
    st.caption("Настраивай появление и исчезновение отдельно для каждого фрагмента. Значения применяются к готовому MP4.")
    if clips:
        for idx, clip in enumerate(clips):
            with st.container(border=True):
                st.markdown(f"**Видео {idx+1}: {clip['name']} · {clip['track']}**")
                fade_cols = st.columns(2)
                with fade_cols[0]:
                    clip["fade_in"] = st.slider("Появление, секунды", 0.0, 3.0,
                        min(3.0, float(clip.get("fade_in", 0.5))), 0.1,
                        key=f"vfadein_{clip['uid']}")
                with fade_cols[1]:
                    clip["fade_out"] = st.slider("Затухание, секунды", 0.0, 3.0,
                        min(3.0, float(clip.get("fade_out", 0.5))), 0.1,
                        key=f"vfadeout_{clip['uid']}")
    if audio:
        for idx, item in enumerate(audio):
            with st.container(border=True):
                st.markdown(f"**Аудио {idx+1}: {item['name']} · {item['track']}**")
                fade_cols = st.columns(2)
                with fade_cols[0]:
                    item["fade_in"] = st.slider("Нарастание звука, секунды", 0.0, 3.0,
                        min(3.0, float(item.get("fade_in", 0.5))), 0.1,
                        key=f"afin_{item['uid']}")
                with fade_cols[1]:
                    item["fade_out"] = st.slider("Затухание звука, секунды", 0.0, 3.0,
                        min(3.0, float(item.get("fade_out", 0.5))), 0.1,
                        key=f"afout_{item['uid']}")

with st.expander("4. Управление положением видео V2", expanded=True):
    v2_clips = [clip for clip in clips if clip.get("track") == "V2"]
    if not v2_clips:
        st.info("Перетащи видеоклип на дорожку V2 — здесь появятся настройки его положения, размера и прозрачности.")
    else:
        v2_ids = [clip["uid"] for clip in v2_clips]
        v2_names = {clip["uid"]: f"{idx + 1}. {clip['name']}" for idx, clip in enumerate(v2_clips)}
        selected_v2_id = st.selectbox(
            "Выбери видеоклип на дорожке V2",
            options=v2_ids,
            format_func=lambda uid: v2_names.get(uid, uid),
            key="studio_v2_control_clip",
        )
        selected_v2_clip = next(clip for clip in v2_clips if clip["uid"] == selected_v2_id)
        size_col, opacity_col = st.columns(2)
        with size_col:
            selected_v2_clip["overlay_scale"] = st.slider(
                "Размер видео V2", 0.10, 1.0,
                float(selected_v2_clip.get("overlay_scale", 0.35)), 0.05,
                key=f"v2panel_scale_{selected_v2_id}",
            )
        with opacity_col:
            selected_v2_clip["overlay_opacity"] = st.slider(
                "Прозрачность видео V2", 0.05, 1.0,
                float(selected_v2_clip.get("overlay_opacity", 1.0)), 0.05,
                key=f"v2panel_opacity_{selected_v2_id}",
            )
        x_col, y_col = st.columns(2)
        with x_col:
            selected_v2_clip["overlay_x"] = st.slider(
                "Положение по горизонтали", 0.0, 100.0,
                float(selected_v2_clip.get("overlay_x", 50.0)), 1.0,
                key=f"v2panel_x_{selected_v2_id}",
            )
        with y_col:
            selected_v2_clip["overlay_y"] = st.slider(
                "Положение по вертикали", 0.0, 100.0,
                float(selected_v2_clip.get("overlay_y", 50.0)), 1.0,
                key=f"v2panel_y_{selected_v2_id}",
            )

with st.expander("5. Предпросмотр и экспорт MP4", expanded=True):
    fmt = st.selectbox("Формат публикации и кадра", list(FORMATS), index=0)
    selected_width, selected_height = FORMATS[fmt]
    st.caption(f"Точный размер итогового MP4: {selected_width} × {selected_height} px")
    framing_options = {
        "Заполнить выбранный кадр — убрать поля, обрезать лишнее": "cover",
        "Сохранить весь исходник — добавить поля при необходимости": "contain",
    }
    framing_label = st.selectbox(
        "Как вписывать исходное видео",
        list(framing_options),
        index=0,
        help="Для вертикального 9:16 режим «Заполнить» убирает чёрные боковые полосы. Режим «Сохранить весь исходник» ничего не обрезает.",
    )
    fit_mode = framing_options[framing_label]
    if "Instagram Reels / Stories" in fmt:
        st.info("Reels / Stories: вертикальный 9:16. Режим «Заполнить» убирает боковые поля у горизонтального файла с вертикальным видео; важные надписи и логотип держи ближе к центру.")
    elif "Instagram лента" in fmt:
        st.info("Лента Instagram: портрет 4:5. Режим «Заполнить» заполняет весь кадр; при необходимости можно сохранить исходник целиком.")
    else:
        st.caption("Выбранный формат задаёт точные размеры MP4. Выбери заполнение кадра или сохранение исходника целиком.")
    fps = st.selectbox("Частота кадров", [24, 25, 30], index=0)
    quality = st.selectbox("Качество MP4", ["Высокое", "Стандартное", "Экономное"], index=1)
    crf = {"Высокое": 19, "Стандартное": 23, "Экономное": 27}[quality]
    st.caption("Дорожки V1/V2 и звук A1/A2 обрабатываются при экспорте. Исходные файлы не изменяются.")

    edit_signature = hashlib.sha256(json.dumps({
        "clips": [{k: v for k, v in x.items() if k != "path"} for x in clips],
        "audio": [{k: v for k, v in x.items() if k != "path"} for x in audio],
        "format": fmt, "fps": fps, "fit_mode": fit_mode,
    }, sort_keys=True, default=str).encode("utf-8")).hexdigest()

    if st.button("▶️ ОБНОВИТЬ ПРЕДПРОСМОТР", use_container_width=True, disabled=not clips):
        try:
            preview_dir = Path(tempfile.mkdtemp(prefix="amp_studio_preview_"))
            preview_path = preview_dir / "AI_MEDIA_PRO_PREVIEW.mp4"
            base_w, base_h = FORMATS[fmt]
            scale = min(1.0, 960.0 / max(base_w, base_h))
            preview_size = (max(2, int(base_w * scale) // 2 * 2),
                            max(2, int(base_h * scale) // 2 * 2))
            with st.spinner("Готовлю облегчённый предпросмотр текущего монтажа…"):
                render_timeline(clips, audio, preview_path, preview_size, fps, 30, fit_mode=fit_mode)
            st.session_state.studio_preview = preview_path.read_bytes()
            st.session_state.studio_preview_signature = edit_signature
            st.success("Предпросмотр обновлён. Это облегчённая копия монтажа; финальный экспорт будет в выбранном разрешении.")
        except Exception as exc:
            st.error(f"Не удалось подготовить предпросмотр: {exc}")

    # Keep the player proportional to the selected output frame: 9:16 gets a portrait player.
    player_width = min(900, max(320, round(720 * selected_width / selected_height)))

    if st.session_state.get("studio_preview"):
        st.subheader("Предпросмотр текущего монтажа")
        if st.session_state.get("studio_preview_signature") == edit_signature:
            st.video(st.session_state.studio_preview, width=player_width)
        else:
            st.warning("Монтаж изменился после последнего предпросмотра. Нажми «Обновить предпросмотр», чтобы увидеть актуальную версию.")

    if st.button("🎞️ СОБРАТЬ MP4", type="primary", use_container_width=True, disabled=not clips):
        try:
            output_dir = Path(tempfile.mkdtemp(prefix="amp_studio_export_"))
            output_path = output_dir / "AI_MEDIA_PRO_VIDEO_STUDIO.mp4"
            with st.spinner("Собираю видеодорожки V1/V2 и аудио A1/A2…"):
                render_timeline(clips, audio, output_path, FORMATS[fmt], fps, crf, fit_mode=fit_mode)
            if not output_path.exists() or output_path.stat().st_size < 1024:
                raise RuntimeError("Выходной MP4 не прошёл проверку размера.")
            st.session_state.studio_output = output_path.read_bytes()
            st.session_state.studio_output_signature = edit_signature
            st.success(f"MP4 готов · {selected_width} × {selected_height} px · {output_path.stat().st_size/1024/1024:.2f} МБ")
        except Exception as exc:
            st.error(f"Не удалось собрать видео: {exc}")

    if st.session_state.get("studio_output"):
        st.header("6. Готовый MP4")
        if st.session_state.get("studio_output_signature") == edit_signature:
            video_data = st.session_state.studio_output
            st.video(video_data, width=player_width)
            st.download_button(
                "⬇️ Скачать готовый MP4",
                data=video_data,
                file_name=f"AI_MEDIA_PRO_VIDEO_STUDIO_{selected_width}x{selected_height}.mp4",
                mime="video/mp4",
                use_container_width=True,
            )
        else:
            st.warning("После последней сборки монтаж или настройки изменились. Обнови предпросмотр и собери MP4 заново, чтобы увидеть актуальный результат.")

