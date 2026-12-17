"""Local, deterministic video export presets for Integrated Publishing.

The original upload is never modified. Exports are MP4 derivatives with the
entire source frame contained over a blurred, scaled background.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import imageio_ffmpeg


VIDEO_FORMATS: dict[str, dict[str, Any]] = {
    "Instagram Reels / Stories — 9:16 — Full HD (1080×1920)": {"slug": "9x16-fhd", "width": 1080, "height": 1920},
    "Instagram Reels / Stories — 9:16 — HD (720×1280)": {"slug": "9x16-hd", "width": 720, "height": 1280},
    "Instagram Reels / Stories — 9:16 — 4K UHD (2160×3840)": {"slug": "9x16-4k", "width": 2160, "height": 3840},
    "Instagram лента — 4:5 — Full HD (1080×1350)": {"slug": "4x5-fhd", "width": 1080, "height": 1350},
    "Instagram лента — 4:5 — HD (864×1080)": {"slug": "4x5-hd", "width": 864, "height": 1080},
    "Горизонтальный — 16:9 — Full HD (1920×1080)": {"slug": "16x9-fhd", "width": 1920, "height": 1080},
    "Горизонтальный — 16:9 — HD (1280×720)": {"slug": "16x9-hd", "width": 1280, "height": 720},
    "Горизонтальный — 16:9 — 4K UHD (3840×2160)": {"slug": "16x9-4k", "width": 3840, "height": 2160},
    "Квадрат — 1:1 — Full HD (1080×1080)": {"slug": "1x1-fhd", "width": 1080, "height": 1080},
    "Квадрат — 1:1 — HD (720×720)": {"slug": "1x1-hd", "width": 720, "height": 720},
}


def transform_video(
    source: str | Path,
    destination: str | Path,
    preset: dict[str, Any],
    *,
    ffmpeg_exe: str | None = None,
    timeout: int = 1800,
) -> Path:
    """Encode an MP4 derivative, preserving the full frame over a blurred fill."""
    source_path = Path(source)
    destination_path = Path(destination)
    if not source_path.is_file():
        raise ValueError("Исходный видеофайл не найден.")
    width, height = int(preset["width"]), int(preset["height"])
    if width < 2 or height < 2 or width % 2 or height % 2:
        raise ValueError("Размеры видео должны быть чётными числами больше нуля.")
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = ffmpeg_exe or imageio_ffmpeg.get_ffmpeg_exe()
    filter_complex = (
        f"[0:v]split=2[bgsrc][fgsrc];"
        f"[bgsrc]scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},boxblur=20:10[bg];"
        f"[fgsrc]scale={width}:{height}:force_original_aspect_ratio=decrease[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[v]"
    )
    command = [
        ffmpeg, "-y", "-i", str(source_path),
        "-filter_complex", filter_complex,
        "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart", "-pix_fmt", "yuv420p",
        str(destination_path),
    ]
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        destination_path.unlink(missing_ok=True)
        raise RuntimeError("Преобразование видео превысило допустимое время.") from exc
    if completed.returncode != 0 or not destination_path.is_file() or destination_path.stat().st_size == 0:
        destination_path.unlink(missing_ok=True)
        detail = (completed.stderr or "").strip().splitlines()
        safe_detail = detail[-1][:300] if detail else "неизвестная ошибка FFmpeg"
        raise RuntimeError(f"Не удалось преобразовать видео: {safe_detail}")
    return destination_path



def extract_video_thumbnail(
    source: str | Path,
    destination: str | Path,
    *,
    ffmpeg_exe: str | None = None,
    timeout: int = 45,
) -> Path:
    """Create a small JPEG poster frame without loading the full video into the UI."""
    source_path = Path(source)
    destination_path = Path(destination)
    if not source_path.is_file():
        raise ValueError("Видео для создания предпросмотра не найдено.")
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = ffmpeg_exe or imageio_ffmpeg.get_ffmpeg_exe()
    base_command = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(source_path), "-frames:v", "1",
        "-vf", "scale=640:640:force_original_aspect_ratio=decrease",
        "-q:v", "4", str(destination_path),
    ]
    try:
        completed = subprocess.run(
            [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
             "-ss", "0.5", "-i", str(source_path), *base_command[7:]],
            capture_output=True, text=True, timeout=timeout, check=False,
        )
        if completed.returncode != 0 or not destination_path.is_file() or destination_path.stat().st_size == 0:
            destination_path.unlink(missing_ok=True)
            completed = subprocess.run(
                base_command, capture_output=True, text=True, timeout=timeout, check=False,
            )
    except subprocess.TimeoutExpired as exc:
        destination_path.unlink(missing_ok=True)
        raise RuntimeError("Создание кадра предпросмотра видео превысило допустимое время.") from exc
    if completed.returncode != 0 or not destination_path.is_file() or destination_path.stat().st_size == 0:
        destination_path.unlink(missing_ok=True)
        raise RuntimeError("Не удалось создать кадр предпросмотра видео.")
    return destination_path
