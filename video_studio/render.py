"""Multi-track FFmpeg renderer for AI MEDIA PRO Video Studio."""
from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image


def ffmpeg() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def run_ffmpeg(args: list[str], timeout: int = 1800) -> subprocess.CompletedProcess:
    result = subprocess.run(
        [ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *args],
        capture_output=True, text=True, timeout=timeout,
    )
    if result.returncode:
        raise RuntimeError((result.stderr or "FFmpeg не смог обработать файл.")[-5000:])
    return result


def probe_duration(path: Path) -> float:
    p = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)],
                       capture_output=True, text=True)
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", p.stderr)
    if match:
        h, m, s = match.groups()
        return max(0.1, int(h) * 3600 + int(m) * 60 + float(s))
    if path.suffix.lower() == ".gif":
        try:
            with Image.open(path) as im:
                total = 0
                for frame_index in range(getattr(im, "n_frames", 1)):
                    im.seek(frame_index)
                    total += max(20, int(im.info.get("duration", 100)))
            return max(0.1, total / 1000)
        except Exception:
            pass
    return 5.0


def _seconds(value: float) -> str:
    return f"{max(0.0, float(value)):.3f}"


def audio_waveform(path: Path, start: float = 0.0, duration: float | None = None,
                   points: int = 240) -> list[float]:
    """Decode a short mono preview and return peak amplitudes for a compact chart."""
    args = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-ss", _seconds(start),
            "-i", str(path)]
    if duration is not None:
        args += ["-t", _seconds(duration)]
    args += ["-vn", "-ac", "1", "-ar", "4000", "-f", "f32le", "pipe:1"]
    result = subprocess.run(args, capture_output=True, timeout=120)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace")[-1200:])
    samples = np.frombuffer(result.stdout, dtype=np.float32)
    if samples.size == 0:
        raise ValueError("В выбранном фрагменте нет читаемого аудио.")
    block = max(1, int(np.ceil(samples.size / max(16, points))))
    return [float(np.max(np.abs(samples[i:i + block])))
            for i in range(0, samples.size, block)]


def render_timeline(clips: list[dict], audio_clips: list[dict], output: Path,
                    size: tuple[int, int], fps: int, crf: int,
                    fit_mode: str = "contain") -> None:
    """Render V1/V2 visual layers and A1/A2 audio layers onto one MP4 timeline.

    Optional source-video audio is mixed with explicit A1/A2 clips.
    fit_mode="cover" fills the selected frame and crops excess edges;
    fit_mode="contain" preserves the complete source and adds black padding.
    """
    if not clips:
        raise ValueError("Добавь хотя бы один видеоклип или изображение.")
    w, h = size
    visual = sorted(clips, key=lambda x: (x.get("track", "V1"), float(x.get("timeline_start", 0))))
    audio = sorted(audio_clips, key=lambda x: (x.get("track", "A1"), float(x.get("timeline_start", 0))))
    total = max(
        [float(c["timeline_start"]) + float(c["end"]) - float(c["start"]) for c in visual]
        + [float(a["timeline_start"]) + float(a["end"]) - float(a["start"]) for a in audio]
        + [1.0]
    )
    with tempfile.TemporaryDirectory(prefix="amp_video_studio_") as tmp:
        work = Path(tmp)
        input_args: list[str] = []
        filters: list[str] = []
        input_index = 0
        source_audio: list[dict] = []

        filters.append(f"color=c=black:s={w}x{h}:r={fps}:d={_seconds(total)},format=rgba[base0]")
        current = "base0"
        lane_order = {"V1": 0, "V2": 1}
        for n, clip in enumerate(visual):
            source = Path(clip["path"])
            source_in = float(clip["start"])
            duration = float(clip["end"]) - source_in
            timeline_start = float(clip["timeline_start"])
            if duration <= 0.15:
                raise ValueError(f"У клипа «{clip['name']}» слишком короткий фрагмент.")
            if timeline_start < 0:
                raise ValueError("Позиция клипа на таймлайне не может быть отрицательной.")
            if clip["kind"] == "image":
                if source.suffix.lower() == ".gif":
                    input_args += ["-stream_loop", "-1", "-i", str(source)]
                else:
                    input_args += ["-loop", "1", "-framerate", str(fps), "-i", str(source)]
            else:
                input_args += ["-ss", _seconds(source_in), "-i", str(source)]
            idx = input_index
            input_index += 1
            if clip["kind"] == "video" and clip.get("keep_source_audio", True):
                probe = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(source)],
                                       capture_output=True, text=True)
                if re.search(r"Audio:", probe.stderr):
                    source_audio.append({
                        "input_index": idx, "duration": duration,
                        "timeline_start": timeline_start,
                        "volume": max(0.0, min(2.0, float(clip.get("source_volume", 0.8)))),
                        "name": clip.get("name", source.name),
                    })
            fade_in = min(max(0.0, float(clip.get("fade_in", 0.5))), duration / 2)
            fade_out = min(max(0.0, float(clip.get("fade_out", 0.5))), duration / 2)
            if clip.get("track", "V1") == "V2":
                overlay_scale = max(0.10, min(1.0, float(clip.get("overlay_scale", 0.35))))
                visual_fit = f"scale={round(w*overlay_scale)}:{round(h*overlay_scale)}:force_original_aspect_ratio=decrease"
            else:
                if fit_mode == "cover":
                    visual_fit = (
                        f"scale={w}:{h}:force_original_aspect_ratio=increase,"
                        f"crop={w}:{h}:(iw-ow)/2:(ih-oh)/2"
                    )
                else:
                    visual_fit = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black"
            base_filter = (
                f"[{idx}:v]trim=duration={_seconds(duration)},setpts=PTS-STARTPTS,"
                f"{visual_fit},setsar=1,fps={fps},format=rgba"
            )
            is_overlay = clip.get("track", "V1") == "V2"
            if fade_in > 0:
                base_filter += f",fade=t=in:st=0:d={_seconds(fade_in)}" + (":alpha=1" if is_overlay else "")
            if fade_out > 0:
                base_filter += f",fade=t=out:st={_seconds(max(0.0, duration-fade_out))}:d={_seconds(fade_out)}" + (":alpha=1" if is_overlay else "")
            if clip.get("track", "V1") == "V2":
                opacity = max(0.05, min(1.0, float(clip.get("overlay_opacity", 1.0))))
                base_filter += f",colorchannelmixer=aa={opacity:.3f}"
            base_filter += f",setpts=PTS+{_seconds(timeline_start)}/TB[clip{n}]"
            filters.append(base_filter)
            out_label = f"base{n+1}"
            if clip.get("track", "V1") == "V2":
                x_pct = max(0.0, min(100.0, float(clip.get("overlay_x", 50.0))))
                y_pct = max(0.0, min(100.0, float(clip.get("overlay_y", 50.0))))
                x_expr = f"(W-w)*{x_pct/100:.4f}"
                y_expr = f"(H-h)*{y_pct/100:.4f}"
            else:
                x_expr, y_expr = "0", "0"
            filters.append(
                f"[{current}][clip{n}]overlay=x={x_expr}:y={y_expr}:eof_action=pass:shortest=0:"
                f"enable='between(t,{_seconds(timeline_start)},{_seconds(timeline_start+duration)})'[{out_label}]"
            )
            current = out_label

        filters.append(f"[{current}]fps={fps},format=yuv420p[vout]")

        audio_labels: list[str] = []
        for n, item in enumerate(audio):
            source = Path(item["path"])
            source_in = float(item["start"])
            duration = float(item["end"]) - source_in
            timeline_start = float(item["timeline_start"])
            if duration <= 0.05:
                raise ValueError(f"Аудиофрагмент «{item['name']}» слишком короткий.")
            input_args += ["-i", str(source)]
            idx = input_index
            input_index += 1
            delay_ms = round(timeline_start * 1000)
            volume = max(0.0, min(2.0, float(item.get("volume", 1.0))))
            label = f"aud{n}"
            filters.append(
                f"[{idx}:a]atrim=start={_seconds(source_in)}:duration={_seconds(duration)},"
                f"asetpts=PTS-STARTPTS,volume={volume:.3f},"
                f"afade=t=in:st=0:d={_seconds(min(float(item.get('fade_in', 0.5)), duration/2))},"
                f"afade=t=out:st={_seconds(max(0,duration-min(float(item.get('fade_out', 0.5)), duration/2)))}:"
                f"d={_seconds(min(float(item.get('fade_out', 0.5)), duration/2))},"
                f"adelay={delay_ms}|{delay_ms},apad=whole_dur={_seconds(total)},"
                f"atrim=duration={_seconds(total)}[{label}]"
            )
            audio_labels.append(f"[{label}]")

        for n, item in enumerate(source_audio):
            idx = item["input_index"]
            duration = float(item["duration"])
            timeline_start = float(item["timeline_start"])
            delay_ms = round(timeline_start * 1000)
            label = f"srcaud{n}"
            fade = min(0.5, duration / 3)
            filters.append(
                f"[{idx}:a]atrim=duration={_seconds(duration)},asetpts=PTS-STARTPTS,"
                f"volume={float(item['volume']):.3f},"
                f"afade=t=in:st=0:d={_seconds(fade)},"
                f"afade=t=out:st={_seconds(max(0,duration-fade))}:d={_seconds(fade)},"
                f"adelay={delay_ms}|{delay_ms},apad=whole_dur={_seconds(total)},"
                f"atrim=duration={_seconds(total)}[{label}]"
            )
            audio_labels.append(f"[{label}]")

        if audio_labels:
            joined = "".join(audio_labels)
            filters.append(
                f"{joined}amix=inputs={len(audio_labels)}:duration=longest:"
                f"dropout_transition=0:normalize=0,alimiter=limit=0.95[aout]"
            )

        output.parent.mkdir(parents=True, exist_ok=True)
        args = [*input_args, "-filter_complex", ";".join(filters), "-map", "[vout]"]
        if audio_labels:
            args += ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"]
        else:
            args += ["-an"]
        args += ["-t", _seconds(total), "-c:v", "libx264", "-preset", "veryfast",
                 "-crf", str(crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output)]
        run_ffmpeg(args)
