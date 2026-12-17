"""Overlay titles, logos and music on an existing video in Video Engine Lite.

Uses the bundled FFmpeg binary and Pillow only; no paid APIs or external services.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

import imageio_ffmpeg
import streamlit as st
from PIL import Image, ImageDraw, ImageFont, ImageOps

from media_library_streamlit import render_yandex_disk_picker

VIDEO_TYPES = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".3gp", ".3g2", ".ts", ".mts", ".m2ts", ".mpg", ".mpeg", ".wmv", ".flv", ".ogv", ".vob"}
AUDIO_TYPES = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".oga", ".flac", ".opus", ".wma", ".aiff", ".aif", ".amr", ".ac3", ".mp2", ".mka"}
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
MAX_VIDEO_SECONDS = 300


def _font(size: int, bold: bool = False):
    filename = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    candidates = [
        f"/usr/share/fonts/truetype/dejavu/{filename}",
        f"/usr/share/fonts/dejavu/{filename}",
        str(Path(ImageFont.__file__).resolve().parent / "fonts" / filename),
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            try:
                return ImageFont.truetype(candidate, max(10, int(size)))
            except Exception:
                pass
    return ImageFont.truetype(filename, max(10, int(size)))


def _wrap(draw, text: str, font, max_width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in str(text).splitlines() or [""]:
        current = ""
        for word in paragraph.split():
            trial = (current + " " + word).strip()
            if draw.textbbox((0, 0), trial, font=font)[2] <= max_width:
                current = trial
            else:
                if current:
                    lines.append(current)
                current = word
        if current:
            lines.append(current)
    return lines


def probe_video(path: str) -> dict:
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(path)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    info = result.stderr or ""

    # FFmpeg versions and containers format the stream description differently.
    # Parse the video stream line independently from the container duration.
    video_line = next(
        (line for line in info.splitlines() if re.search(r"\bVideo:", line)),
        "",
    )
    video_match = re.search(r"\bVideo:.*?\b(\d{2,5})\s*x\s*(\d{2,5})\b", video_line)

    duration_match = re.search(
        r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info
    )
    duration = None
    if duration_match:
        hours, minutes, seconds = duration_match.groups()
        duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)

    # Some files (notably certain MOV/MP4 variants) report Duration: N/A.
    # In that case, ask FFmpeg to walk the video packets and report the last
    # timestamp. Stream-copying to the null muxer avoids decoding every frame.
    if duration is None and video_match:
        timestamp_result = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-loglevel", "info", "-stats", "-i", str(path),
                "-map", "0:v:0", "-c:v", "copy", "-f", "null", "-",
            ],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        timestamp_info = (timestamp_result.stderr or "") + "\n" + (timestamp_result.stdout or "")
        timestamps = re.findall(
            r"(?:time=|out_time=)(\d+):(\d+):(\d+(?:\.\d+)?)",
            timestamp_info,
        )
        if timestamps:
            hours, minutes, seconds = timestamps[-1]
            duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)

    if not video_match:
        detail = video_line.strip() or "Видеопоток не обнаружен."
        raise ValueError(
            "FFmpeg не распознал видеопоток или его разрешение. "
            f"Строка FFmpeg: {detail[:700]}"
        )
    if duration is None or duration <= 0:
        detail = info[-1200:].strip() or "FFmpeg не вернул сведения о файле."
        raise ValueError(
            "FFmpeg распознал видео, но не смог определить его длительность. "
            "Возможно, файл повреждён или в контейнере отсутствуют временные метки. "
            f"Диагностика FFmpeg: {detail}"
        )
    if duration > MAX_VIDEO_SECONDS:
        raise ValueError(f"Для облачного Lite пока ограничена длительность ролика: не более {MAX_VIDEO_SECONDS // 60} минут.")
    width, height = int(video_match.group(1)), int(video_match.group(2))
    # FFmpeg autorotates decoded frames by default. Reflect display-matrix
    # rotation in the probed dimensions so the raw-frame encoder matches them.
    rotation_match = re.search(r"rotation of (-?\d+(?:\.\d+)?)", info, re.IGNORECASE)
    if rotation_match and int(round(float(rotation_match.group(1)))) % 180:
        width, height = height, width
    fps_match = re.search(r"\b(\d+(?:\.\d+)?)\s*fps\b", video_line)
    source_fps = float(fps_match.group(1)) if fps_match else 25.0
    if not 1.0 <= source_fps <= 120.0:
        source_fps = 25.0
    return {
        "duration": duration,
        "width": width,
        "height": height,
        "fps": source_fps,
        "has_audio": bool(re.search(r"\bAudio:", info)),
    }


def _compose_frame(frame: Image.Image, cfg: dict, t: float) -> Image.Image:
    width, height = frame.size
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    margin = max(18, int(width * 0.045))
    fade = max(0.0, min(1.0, t / 0.25, (float(cfg["duration"]) - t) / 0.25))
    alpha = int(220 * fade)

    logo_path = cfg.get("logo") or ""
    if logo_path and Path(logo_path).is_file():
        try:
            with Image.open(logo_path) as source:
                logo = ImageOps.exif_transpose(source).convert("RGBA")
            max_width = int(width * float(cfg.get("logo_scale", 0.22)))
            max_height = int(height * 0.18)
            logo.thumbnail((max(24, max_width), max(24, max_height)), Image.Resampling.LANCZOS)
            # Logo opacity follows the same short fade envelope as the text.
            if logo.mode == "RGBA":
                logo_alpha = logo.getchannel("A").point(lambda value: int(value * fade))
                logo.putalpha(logo_alpha)
            position = cfg.get("logo_position", "Вверху справа")
            if position == "Вверху слева":
                xy = (margin, margin)
            elif position == "Внизу слева":
                xy = (margin, height - logo.height - margin)
            elif position == "Внизу справа":
                xy = (width - logo.width - margin, height - logo.height - margin)
            else:
                xy = (width - logo.width - margin, margin)
            overlay.alpha_composite(logo, (max(0, xy[0]), max(0, xy[1])))
        except Exception as exc:
            raise ValueError(f"Не удалось наложить логотип: {exc}") from exc

    title = str(cfg.get("title") or "").strip()
    subtitle = str(cfg.get("subtitle") or "").strip()
    tag = str(cfg.get("tag") or "").strip()
    max_text_width = int(width * 0.88)
    # Slightly stronger text hierarchy for advertising overlays (+20%).
    title_size = max(22, int(width * 0.055 * 1.20))
    subtitle_size = max(18, int(width * 0.034 * 1.20))
    tag_size = max(16, int(width * 0.027 * 1.20))

    blocks = []
    if title:
        font = _font(title_size, True)
        blocks.append((_wrap(draw, title, font, max_text_width), font, (255, 255, 255, alpha), 1.22))
    if subtitle:
        font = _font(subtitle_size)
        blocks.append((_wrap(draw, subtitle, font, max_text_width), font, (205, 230, 255, alpha), 1.35))

    if blocks:
        heights = [sum(int(font.size * line_gap) for _ in lines) for lines, font, _, line_gap in blocks]
        total_height = sum(heights) + int(height * 0.025) * (len(blocks) - 1)
        y = max(margin, (height - total_height) // 2)
        for block_index, (lines, font, color, line_gap) in enumerate(blocks):
            for line in lines:
                box = draw.textbbox((0, 0), line, font=font)
                x = (width - (box[2] - box[0])) // 2
                if block_index == 0:
                    # Main title: crisp white lettering with a restrained blue-violet glow.
                    draw.text((x, y), line, font=font, fill=(255, 255, 255, alpha),
                              stroke_width=max(4, font.size // 7),
                              stroke_fill=(65, 75, 235, int(alpha * 0.22)))
                    draw.text((x, y), line, font=font, fill=(255, 255, 255, alpha),
                              stroke_width=max(2, font.size // 15),
                              stroke_fill=(25, 175, 255, int(alpha * 0.72)))
                    draw.text((x, y), line, font=font, fill=(255, 255, 255, alpha))
                else:
                    # Supporting line: cool light-blue lettering, softer violet edge.
                    draw.text((x + 2, y + 3), line, font=font,
                              fill=(0, 0, 0, int(alpha * 0.65)))
                    draw.text((x, y), line, font=font, fill=(205, 225, 255, alpha),
                              stroke_width=max(1, font.size // 28),
                              stroke_fill=(105, 95, 220, int(alpha * 0.8)))
                y += int(font.size * line_gap)
            if block_index < len(blocks) - 1:
                y += int(height * 0.025)

    if tag:
        font = _font(tag_size, True)
        lines = _wrap(draw, tag, font, int(width * 0.82))
        line_height = int(font.size * 1.35)
        box_height = line_height * len(lines) + int(height * 0.025)
        widths = [draw.textbbox((0, 0), line, font=font)[2] for line in lines]
        box_width = min(int(width * 0.9), max(widths, default=0) + int(width * 0.07))
        x0 = (width - box_width) // 2
        y0 = height - box_height - margin
        # AI MEDIA PRO signature: translucent blue-to-violet gradient with a cool luminous edge.
        panel_width = max(1, box_width)
        panel_height = max(1, box_height)
        gradient = Image.new("RGBA", (panel_width, panel_height), (0, 0, 0, 0))
        gradient_pixels = gradient.load()
        left_color = (18, 105, 245)
        right_color = (116, 55, 205)
        panel_alpha = int(218 * fade)
        for gx in range(panel_width):
            ratio = gx / max(1, panel_width - 1)
            color = tuple(int(left_color[i] * (1 - ratio) + right_color[i] * ratio) for i in range(3))
            for gy in range(panel_height):
                gradient_pixels[gx, gy] = (*color, panel_alpha)
        mask = Image.new("L", (panel_width, panel_height), 0)
        mask_draw = ImageDraw.Draw(mask)
        radius = max(8, int(width * 0.018))
        mask_draw.rounded_rectangle((0, 0, panel_width - 1, panel_height - 1), radius=radius, fill=255)
        gradient.putalpha(Image.eval(mask, lambda value: int(value * fade)))
        overlay.alpha_composite(gradient, (x0, y0))
        draw.rounded_rectangle(
            (x0, y0, x0 + box_width, y0 + box_height),
            radius=radius,
            outline=(150, 210, 255, int(235 * fade)),
            width=max(1, width // 700),
        )
        for index, line in enumerate(lines):
            text_width = widths[index]
            text_x = (width - text_width) // 2
            text_y = y0 + int(height * 0.012) + index * line_height
            draw.text((text_x + 2, text_y + 2), line, font=font,
                      fill=(15, 20, 55, int(alpha * 0.7)))
            draw.text((text_x, text_y), line, font=font, fill=(255, 255, 255, alpha),
                      stroke_width=max(1, font.size // 30),
                      stroke_fill=(35, 65, 145, int(alpha * 0.8)))

    return Image.alpha_composite(frame.convert("RGBA"), overlay).convert("RGB")


def render_video_overlay(cfg: dict, progress: Callable[[int], None] | None = None) -> Path:
    progress = progress or (lambda value: None)
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    source = Path(cfg["source"])
    output = Path(cfg["output"])
    if not source.is_file():
        raise FileNotFoundError(f"Исходное видео не найдено: {source}")
    metadata = probe_video(str(source))
    width = int(cfg.get("output_width") or metadata["width"])
    height = int(cfg.get("output_height") or metadata["height"])
    aspect_mode = str(cfg.get("aspect_mode", "original"))
    # H.264 + yuv420p is the most widely compatible MP4 profile and requires
    # even frame dimensions. Pad by at most one pixel rather than stretching.
    width += width % 2
    height += height % 2
    if width < 2 or height < 2:
        raise ValueError("Размер итогового кадра должен быть не меньше 2×2.")
    fps = float(cfg.get("fps") or metadata.get("fps") or 25.0)
    if not 1.0 <= fps <= 120.0:
        raise ValueError("Частота кадров должна быть от 1 до 120 FPS.")
    fps_arg = f"{fps:.3f}".rstrip("0").rstrip(".")
    duration = float(metadata["duration"])
    frame_count = max(1, int(math.ceil(duration * fps)))
    silent_path = output.with_name(output.stem + "_silent.mp4")
    mux_path = output.with_name(output.stem + "_mux.mp4")
    output.parent.mkdir(parents=True, exist_ok=True)

    music_path = str(cfg.get("music") or "")
    if music_path and not Path(music_path).is_file():
        raise FileNotFoundError(f"Файл музыки не найден: {music_path}")
    logo_path = str(cfg.get("logo") or "")
    if logo_path and not Path(logo_path).is_file():
        raise FileNotFoundError(f"Файл логотипа не найден: {logo_path}")
    if logo_path:
        try:
            with Image.open(logo_path) as logo_test:
                logo_test.verify()
        except Exception as exc:
            raise ValueError(f"Файл логотипа повреждён или не поддерживается: {exc}") from exc

    if aspect_mode == "9:16":
        video_filter = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height}:(iw-ow)/2:(ih-oh)/2,fps={fps_arg}"
        )
    else:
        # Keep the original display frame; only a one-pixel pad may be added
        # for odd dimensions required by the broadly compatible yuv420p codec.
        video_filter = f"pad={width}:{height}:0:0:black,fps={fps_arg}"

    decode_cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(source),
        "-an", "-vf", video_filter,
        "-frames:v", str(frame_count), "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    encode_cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}",
        "-r", fps_arg, "-i", "-", "-an", "-c:v", "libx264",
        "-preset", "ultrafast", "-crf", str(cfg.get("crf", 23)),
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(silent_path),
    ]
    decoder = subprocess.Popen(decode_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    encoder = subprocess.Popen(encode_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE)
    frame_bytes = width * height * 3
    rendered = 0
    try:
        for index in range(frame_count):
            raw = decoder.stdout.read(frame_bytes)
            if len(raw) != frame_bytes:
                break
            frame = Image.frombytes("RGB", (width, height), raw)
            composed = _compose_frame(frame, cfg, index / fps)
            encoder.stdin.write(composed.tobytes())
            rendered += 1
            if index % max(1, int(fps // 2)) == 0:
                progress(int(rendered * 85 / frame_count))
        decoder.stdout.close()
        decoder_error = decoder.stderr.read().decode("utf-8", "replace")
        decoder_code = decoder.wait()
        encoder.stdin.close()
        encoder_error = encoder.stderr.read().decode("utf-8", "replace")
        encoder_code = encoder.wait()
        if decoder_code:
            raise RuntimeError("Ошибка декодирования исходного видео: " + decoder_error[-1800:])
        if encoder_code:
            raise RuntimeError("Ошибка кодирования видео: " + encoder_error[-1800:])
        if rendered == 0:
            raise RuntimeError("Из исходного видео не удалось прочитать ни одного кадра.")
        if rendered < frame_count:
            duration = rendered / fps

        has_original_audio = bool(cfg.get("keep_original_audio", True) and metadata["has_audio"])
        original_volume = max(0.0, min(2.0, float(cfg.get("original_volume", 0.8))))
        music_volume = max(0.0, min(2.0, float(cfg.get("music_volume", 0.35))))
        audio_inputs = []
        filters = []
        if has_original_audio:
            audio_inputs += ["-i", str(source)]
            filters.append(
                f"[1:a:0]atrim=duration={duration:.6f},asetpts=PTS-STARTPTS,"
                f"volume={original_volume:.4f}[orig]"
            )
        if music_path:
            music_index = 2 if has_original_audio else 1
            audio_inputs += ["-stream_loop", "-1", "-i", music_path]
            filters.append(
                f"[{music_index}:a:0]atrim=duration={duration:.6f},asetpts=PTS-STARTPTS,"
                f"volume={music_volume:.4f}[music]"
            )

        if has_original_audio and music_path:
            filters.append(
                "[orig][music]amix=inputs=2:duration=longest:dropout_transition=2:"
                "normalize=0,alimiter=limit=0.95[aout]"
            )
            audio_map = "[aout]"
        elif has_original_audio:
            filters.append("[orig]alimiter=limit=0.95[aout]")
            audio_map = "[aout]"
        elif music_path:
            filters.append("[music]alimiter=limit=0.95[aout]")
            audio_map = "[aout]"
        else:
            audio_map = ""

        if audio_map:
            command = [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(silent_path), *audio_inputs,
                "-filter_complex", ";".join(filters),
                "-map", "0:v:0", "-map", audio_map, "-t", f"{duration:.6f}",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart", str(mux_path),
            ]
            mux = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if mux.returncode:
                raise RuntimeError("Не удалось собрать звуковые дорожки: " +
                                   mux.stderr.decode("utf-8", "replace")[-1800:])
            shutil.move(str(mux_path), str(output))
        else:
            shutil.move(str(silent_path), str(output))
        silent_path.unlink(missing_ok=True)

        verify = subprocess.run(
            [ffmpeg, "-v", "error", "-i", str(output), "-f", "null", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        if verify.returncode:
            raise RuntimeError("Проверка итогового MP4 не пройдена: " +
                               verify.stderr.decode("utf-8", "replace")[-1500:])
        progress(100)
        return output
    except Exception:
        for process in (decoder, encoder):
            try:
                process.kill()
            except Exception:
                pass
        silent_path.unlink(missing_ok=True)
        mux_path.unlink(missing_ok=True)
        raise


def _save_upload(upload, folder: str, prefix: str) -> str:
    suffix = Path(upload.name).suffix.lower()
    target = Path(folder) / f"{prefix}_{time.time_ns()}{suffix}"
    target.write_bytes(upload.getbuffer())
    return str(target)


def render_video_overlay_mode(workdir: str) -> None:
    st.header("Оформить готовое видео")
    st.info("Загрузите готовый ролик, добавьте логотип, рекламные надписи и музыку. Исходный видеоряд сохраняется; поверх него накладываются выбранные элементы.")
    st.caption("Поддерживаются распространённые видеоформаты MP4, MOV, AVI, MKV, WEBM, M4V, 3GP, TS, MPG, WMV и FLV; аудио MP3, WAV, M4A, AAC, OGG, FLAC, OPUS, WMA и AIFF; изображения PNG, JPG, WEBP, BMP, TIFF и GIF. Читаемость зависит от кодека внутри файла. Максимальная длительность — 5 минут.")

    disk_items = render_yandex_disk_picker(
        key_prefix="video_engine_overlay",
        allowed_extensions=VIDEO_TYPES | AUDIO_TYPES | IMAGE_TYPES,
    )
    for item in disk_items:
        ext = Path(item["filename"]).suffix.lower()
        signature = hashlib.sha256(item["data"]).hexdigest()
        target = Path(workdir) / f"overlay_disk_{signature[:16]}{ext}"
        if ext in VIDEO_TYPES:
            if signature != st.session_state.get("overlay_video_signature"):
                target.write_bytes(item["data"])
                st.session_state.overlay_video_path = str(target)
                st.session_state.overlay_video_signature = signature
        elif ext in AUDIO_TYPES:
            target.write_bytes(item["data"])
            st.session_state.overlay_music_path = str(target)
        elif ext in IMAGE_TYPES:
            target.write_bytes(item["data"])
            st.session_state.overlay_logo_path = str(target)

    uploaded_video = st.file_uploader(
        "Готовое видео с компьютера", type=sorted(x.lstrip(".") for x in VIDEO_TYPES),
        key="overlay_video_upload",
    )
    if uploaded_video:
        signature = hashlib.sha256(uploaded_video.getbuffer()).hexdigest()
        if signature != st.session_state.get("overlay_video_upload_signature"):
            st.session_state.overlay_video_path = _save_upload(uploaded_video, workdir, "source_video")
            st.session_state.overlay_video_upload_signature = signature

    col_logo, col_music = st.columns(2)
    with col_logo:
        logo_upload = st.file_uploader("Логотип (PNG с прозрачностью предпочтительнее)", type=sorted(x.lstrip(".") for x in IMAGE_TYPES), key="overlay_logo_upload")
        if logo_upload:
            signature = hashlib.sha256(logo_upload.getbuffer()).hexdigest()
            if signature != st.session_state.get("overlay_logo_upload_signature"):
                st.session_state.overlay_logo_path = _save_upload(logo_upload, workdir, "overlay_logo")
                st.session_state.overlay_logo_upload_signature = signature
        logo_path = st.session_state.get("overlay_logo_path", "")
        if logo_path and Path(logo_path).is_file():
            st.caption("Логотип выбран: " + Path(logo_path).name)
            logo_position = st.selectbox("Положение логотипа", ["Вверху справа", "Вверху слева", "Внизу справа", "Внизу слева"], key="overlay_logo_position")
            logo_scale = st.slider("Размер логотипа", 0.08, 0.40, 0.22, 0.01, key="overlay_logo_scale")
        else:
            logo_position, logo_scale = "Вверху справа", 0.22
    with col_music:
        music_upload = st.file_uploader("Музыка (необязательно)", type=sorted(x.lstrip(".") for x in AUDIO_TYPES), key="overlay_music_upload")
        if music_upload:
            signature = hashlib.sha256(music_upload.getbuffer()).hexdigest()
            if signature != st.session_state.get("overlay_music_upload_signature"):
                st.session_state.overlay_music_path = _save_upload(music_upload, workdir, "overlay_music")
                st.session_state.overlay_music_upload_signature = signature
        music_path = st.session_state.get("overlay_music_path", "")
        if music_path and Path(music_path).is_file():
            st.caption("Музыка выбрана: " + Path(music_path).name)

    video_path = st.session_state.get("overlay_video_path", "")
    if not video_path or not Path(video_path).is_file():
        st.warning("Сначала выберите видео на Яндекс.Диске или загрузите его с компьютера.")
        return

    # На компьютере оставляем компактный предпросмотр (1/3 ширины),
    # а на узком экране телефона разворачиваем плеер на всю ширину.
    # CSS ограничен горизонтальными блоками, содержащими именно st.video.
    st.markdown(
        """
        <style>
        @media (max-width: 700px) {
          div[data-testid="stHorizontalBlock"]:has(div[data-testid="stVideo"]) {
            display: flex !important;
            flex-wrap: wrap !important;
          }
          div[data-testid="stHorizontalBlock"]:has(div[data-testid="stVideo"]) > div[data-testid="column"]:has(div[data-testid="stVideo"]) {
            display: block !important;
            flex: 1 1 100% !important;
            width: 100% !important;
            min-width: 100% !important;
            max-width: 100% !important;
          }
          div[data-testid="stHorizontalBlock"]:has(div[data-testid="stVideo"]) > div[data-testid="column"]:not(:has(div[data-testid="stVideo"])) {
            display: none !important;
          }
          div[data-testid="stVideo"], div[data-testid="stVideo"] video {
            width: 100% !important;
            max-width: 100% !important;
          }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    try:
        metadata = probe_video(video_path)
        aspect_choice = st.selectbox(
            "Формат итогового видео",
            ["Как в исходнике", "Вертикальный 9:16 (Full HD или выше)"],
            key="overlay_aspect_mode",
            help="В режиме 9:16 кадр заполняется полностью: лишние края исходного видео обрезаются по центру.",
        )
        if aspect_choice == "Вертикальный 9:16 (Full HD или выше)":
            output_height = max(1920, metadata["height"])
            output_height += output_height % 2
            output_width = int(round((output_height * 9 / 16) / 2) * 2)
            aspect_mode = "9:16"
        else:
            output_width = metadata["width"] + metadata["width"] % 2\n            output_height = metadata["height"] + metadata["height"] % 2
            aspect_mode = "original"
        # Keep the source preview compact so it does not dominate the editing controls.
        preview_col, _ = st.columns([1, 2])
        with preview_col:
            st.video(video_path)
        st.caption(
            f"Исходник: {metadata['width']}×{metadata['height']} · "
            f"Итог: {output_width}×{output_height} · "
            f"{metadata['duration']:.1f} сек. · "
            + ("есть исходная звуковая дорожка" if metadata["has_audio"] else "исходной звуковой дорожки нет")
        )
    except Exception as exc:
        st.error(f"Не удалось прочитать видео: {exc}")
        return

    st.subheader("Надписи поверх видео")
    title = st.text_input("Главный заголовок", placeholder="Например: Ремонт телевизоров в Армавире", key="overlay_title")
    subtitle = st.text_input("Дополнительная надпись", placeholder="Например: Ремонт подсветки и блоков питания", key="overlay_subtitle")
    tag = st.text_input("Нижняя рекламная плашка", placeholder="Например: Звоните +7 929 850-19-93", key="overlay_tag")

    audio_col1, audio_col2 = st.columns(2)
    with audio_col1:
        keep_audio = st.checkbox("Сохранить звук исходного видео", value=metadata["has_audio"], key="overlay_keep_audio")
        original_volume = st.slider("Громкость исходного звука", 0.0, 1.5, 0.8, 0.05, key="overlay_original_volume")
    with audio_col2:
        if music_path and Path(music_path).is_file():
            music_volume = st.slider("Громкость добавленной музыки", 0.0, 1.5, 0.35, 0.05, key="overlay_music_volume")
        else:
            music_volume = 0.35
            st.caption("Добавьте музыку, чтобы появилась настройка её громкости.")

    output_name = st.text_input("Имя итогового MP4", "video_with_advertising.mp4", key="overlay_output_name")
    if st.button("НАЛОЖИТЬ ТЕКСТ, ЛОГОТИП И МУЗЫКУ", type="primary", use_container_width=True, key="overlay_render"):
        if not any([title.strip(), subtitle.strip(), tag.strip(), logo_path, music_path]):
            st.error("Добавьте надпись, логотип или музыкальную дорожку.")
            return
        safe_name = Path(output_name.strip() or "video_with_advertising.mp4").name
        if not safe_name.lower().endswith(".mp4"):
            safe_name += ".mp4"
        output = Path(workdir) / safe_name
        progress = st.progress(0)
        status = st.empty()

        def update(value: int):
            value = max(0, min(100, int(value)))
            progress.progress(value, text=f"Обработка видео… {value}%")
            status.info(f"Обработка видео… {value}%")

        cfg = {
            "source": video_path, "output": str(output), "duration": metadata["duration"],
            "title": title, "subtitle": subtitle, "tag": tag, "logo": logo_path,
            "logo_position": logo_position, "logo_scale": logo_scale,
            "music": music_path, "keep_original_audio": keep_audio,
            "original_volume": original_volume, "music_volume": music_volume,
            "fps": metadata.get("fps", 25), "crf": 23,
            "aspect_mode": aspect_mode,
            "output_width": output_width, "output_height": output_height,
        }
        try:
            result = render_video_overlay(cfg, update)
            status.success("Готово: исходное видео оформлено, MP4 проверен декодированием FFmpeg.")
            st.subheader("Предпросмотр готового видео")
            # Keep the player compact: one third of the content width.
            # Streamlit preserves the source video's aspect ratio automatically.
            preview_col, _ = st.columns([1, 2], gap="small")
            with preview_col:
                st.video(str(result))
            st.download_button(
                "⬇️ Скачать готовый MP4",
                data=result.read_bytes(),
                file_name=safe_name,
                mime="video/mp4",
                type="primary",
                use_container_width=False,
            )
            st.caption(f"Размер итогового файла: {result.stat().st_size / 1024 / 1024:.2f} МБ")
            st.session_state.overlay_last_output = str(result)
        except Exception as exc:
            status.error(f"Не удалось обработать видео: {exc}")
