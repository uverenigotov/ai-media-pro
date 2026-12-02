"""FFmpeg rendering core for the isolated AI MEDIA PRO Video Studio."""
from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
from PIL import Image


def ffmpeg() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def run_ffmpeg(args: list[str], timeout: int = 900) -> subprocess.CompletedProcess:
    result = subprocess.run(
        [ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *args],
        capture_output=True, text=True, timeout=timeout,
    )
    if result.returncode:
        raise RuntimeError((result.stderr or "FFmpeg не смог обработать файл.")[-3500:])
    return result


def probe_duration(path: Path) -> float:
    p = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)],
                       capture_output=True, text=True)
    match = re.search(r"Duration:\\s*(\\d+):(\\d+):(\\d+(?:\\.\\d+)?)", p.stderr)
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


def render_timeline(clips: list[dict], output: Path, size: tuple[int, int],
                    fps: int, transition: float, music: Path | None,
                    music_volume: float, crf: int) -> None:
    if not clips:
        raise ValueError("Добавь хотя бы один клип.")
    w, h = size
    with tempfile.TemporaryDirectory(prefix="amp_video_studio_") as tmp:
        work = Path(tmp)
        segments: list[Path] = []
        total_duration = 0.0
        for index, clip in enumerate(clips, start=1):
            source = Path(clip["path"])
            duration = float(clip["end"]) - float(clip["start"])
            if duration <= 0.15:
                raise ValueError(f"У клипа «{clip['name']}» слишком короткий фрагмент.")
            fade = min(transition, duration / 3)
            vf = (
                f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,"
                f"setsar=1,fps={fps},format=yuv420p"
            )
            if fade > 0:
                vf += f",fade=t=in:st=0:d={fade:.3f},fade=t=out:st={max(0,duration-fade):.3f}:d={fade:.3f}"
            segment = work / f"segment_{index:03d}.mp4"
            args: list[str] = []
            if clip["kind"] == "image":
                if source.suffix.lower() == ".gif":
                    args += ["-stream_loop", "-1", "-i", str(source)]
                else:
                    args += ["-loop", "1", "-framerate", str(fps), "-i", str(source)]
                args += ["-t", f"{duration:.3f}"]
            else:
                args += ["-ss", f"{float(clip['start']):.3f}", "-i", str(source),
                         "-t", f"{duration:.3f}"]
            args += ["-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast",
                     "-crf", str(crf), "-movflags", "+faststart", str(segment)]
            run_ffmpeg(args)
            segments.append(segment)
            total_duration += duration

        concat_file = work / "concat.txt"
        concat_file.write_text("".join(f"file '{p.as_posix()}'\\n" for p in segments), encoding="utf-8")
        silent = work / "silent.mp4"
        run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(concat_file),
                    "-c", "copy", "-movflags", "+faststart", str(silent)])
        if music:
            run_ffmpeg(["-i", str(silent), "-stream_loop", "-1", "-i", str(music),
                        "-map", "0:v:0", "-map", "1:a:0", "-t", f"{total_duration:.3f}",
                        "-af", f"volume={music_volume:.2f},afade=t=in:st=0:d=1.2,afade=t=out:st={max(0,total_duration-1.5):.3f}:d=1.5",
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                        "-shortest", "-movflags", "+faststart", str(output)])
        else:
            run_ffmpeg(["-i", str(silent), "-c", "copy", "-movflags", "+faststart", str(output)])
