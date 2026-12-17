"""Regression tests for Video Engine Lite's overlay, logo and audio paths."""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
from PIL import Image

from video_overlay import (
    AUDIO_TYPES, IMAGE_TYPES, VIDEO_TYPES, probe_video, render_video_overlay,
)

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


def run(args):
    result = subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", *args],
                            capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", "replace")[-2000:])


def has_audio(path: Path) -> bool:
    result = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path)],
                            capture_output=True, text=True)
    return "Audio:" in result.stderr


def main():
    assert {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".3gp", ".wmv"} <= VIDEO_TYPES
    assert {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus", ".wma"} <= AUDIO_TYPES
    assert {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"} <= IMAGE_TYPES

    with tempfile.TemporaryDirectory(prefix="lite_overlay_regression_") as tmp:
        root = Path(tmp)
        source = root / "source.mp4"
        silent = root / "silent.mp4"
        music = root / "music.wav"
        logo = root / "logo.png"
        blue_bg = root / "blue_bg.mp4"

        run(["-f", "lavfi", "-i", "testsrc=size=320x240:rate=10:duration=2",
             "-f", "lavfi", "-i", "sine=frequency=330:duration=2",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)])
        run(["-f", "lavfi", "-i", "testsrc=size=320x240:rate=10:duration=2",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", str(silent)])
        run(["-f", "lavfi", "-i", "color=c=blue:s=320x240:r=10:d=2",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", str(blue_bg)])
        run(["-f", "lavfi", "-i", "sine=frequency=660:duration=1",
             "-c:a", "pcm_s16le", str(music)])
        Image.new("RGBA", (80, 40), (255, 0, 0, 255)).save(logo)

        meta = probe_video(str(source))
        assert meta["has_audio"] and abs(meta["fps"] - 10) < 0.1, meta

        # Source-only: the original-volume control must pass through the audio filter.
        source_only = root / "source_only.mp4"
        render_video_overlay({
            "source": str(source), "output": str(source_only), "duration": 2,
            "keep_original_audio": True, "original_volume": 0.25, "fps": meta["fps"],
        })
        assert has_audio(source_only), "Original audio was lost when no music was selected."

        # Music-only: added music must be volume-adjusted even when source has no audio.
        music_only = root / "music_only.mp4"
        render_video_overlay({
            "source": str(silent), "output": str(music_only), "duration": 2,
            "keep_original_audio": False, "music": str(music), "music_volume": 0.2,
        })
        assert has_audio(music_only), "Music-only export did not create an audio stream."

        # Mix: both tracks must survive the mix and decode cleanly.
        mixed = root / "mixed.mp4"
        render_video_overlay({
            "source": str(source), "output": str(mixed), "duration": 2,
            "keep_original_audio": True, "original_volume": 0.7,
            "music": str(music), "music_volume": 0.2,
        })
        assert has_audio(mixed), "Mixed export is missing audio."
        run(["-v", "error", "-i", str(mixed), "-f", "null", "-"])

        # Portrait export must use the exact requested 9:16 canvas.
        portrait = root / "portrait_9x16.mp4"
        render_video_overlay({
            "source": str(source), "output": str(portrait), "duration": 2,
            "keep_original_audio": True, "music": str(music),
            "aspect_mode": "9:16", "output_width": 360, "output_height": 640,
        })
        portrait_probe = subprocess.run([FFMPEG, "-hide_banner", "-i", str(portrait)],
                                        capture_output=True, text=True)
        assert "360x640" in portrait_probe.stderr, portrait_probe.stderr[-1000:]

        # Logo must fade in instead of appearing at full opacity on the first frame.
        logo_output = root / "logo_fade.mp4"
        render_video_overlay({
            "source": blue_bg, "output": str(logo_output), "duration": 2,
            "logo": str(logo), "logo_position": "Вверху слева", "logo_scale": 0.25,
        })
        early = root / "early.png"
        late = root / "late.png"
        run(["-ss", "0.05", "-i", str(logo_output), "-frames:v", "1", str(early)])
        run(["-ss", "0.8", "-i", str(logo_output), "-frames:v", "1", str(late)])
        early_pixel = Image.open(early).convert("RGB").getpixel((25, 25))
        late_pixel = Image.open(late).convert("RGB").getpixel((25, 25))
        if late_pixel[0] - early_pixel[0] < 40:
            raise AssertionError(f"Logo fade-in was not applied: early={early_pixel}, late={late_pixel}")

        # Odd source dimensions are padded minimally for broadly compatible yuv420p;
        # source FPS is retained instead of being forced to 25.
        odd = root / "odd.mp4"
        run(["-f", "lavfi", "-i", "testsrc=size=321x241:rate=12.5:duration=1",
             "-c:v", "libx264", "-pix_fmt", "yuv444p", str(odd)])
        odd_meta = probe_video(str(odd))
        odd_out = root / "odd_out.mp4"
        render_video_overlay({
            "source": str(odd), "output": str(odd_out), "duration": 1,
            "keep_original_audio": False,
        })
        result = subprocess.run([FFMPEG, "-hide_banner", "-i", str(odd_out)],
                                capture_output=True, text=True)
        assert "322x242" in result.stderr, result.stderr[-1000:]
        assert abs(odd_meta["fps"] - 12.5) < 0.2, odd_meta
        output_meta = probe_video(str(odd_out))
        assert abs(output_meta["fps"] - 12.5) < 0.2, output_meta

    print("PASS Lite overlay regressions: logo fade, source-only audio, music-only audio, mixed audio, odd dimensions, source FPS and expanded media types")


if __name__ == "__main__":
    main()
