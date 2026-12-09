from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
from PIL import Image

from render import audio_waveform, probe_duration, render_timeline
from timeline_constraints import find_nearest_video_slot, video_lane_overlaps

ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()

# Same-lane video clips must not overlap; V1 and V2 remain independent layers.
slot_items = [
    {"sha": "a", "track": "V1", "timeline_start": 0.0, "start": 0.0, "end": 2.0},
    {"sha": "b", "track": "V1", "timeline_start": 3.0, "start": 0.0, "end": 5.0},
    {"sha": "c", "track": "V2", "timeline_start": 0.5, "start": 0.0, "end": 2.5},
]
slot = find_nearest_video_slot(slot_items, "a", "V1", 2.5, 2.0, 10.0)
if slot is None or abs(slot - 1.0) > 0.001:
    raise AssertionError(f"Nearest free video slot was incorrect: {slot}")
if not video_lane_overlaps(slot_items, "a", "V1", 1.5, 2.0):
    raise AssertionError("Overlapping V1 placement was not detected")
if video_lane_overlaps(slot_items, "c", "V2", 0.5, 2.0):
    raise AssertionError("V1/V2 cross-layer overlap should remain allowed")

# Two instances may share one source hash but must have independent timeline identity.
duplicate_items = [
    {"uid": "original", "sha": "same-file", "track": "V1", "timeline_start": 0.0, "start": 0.0, "end": 2.0},
    {"uid": "neighbor", "sha": "other-file", "track": "V1", "timeline_start": 4.0, "start": 0.0, "end": 2.0},
]
duplicate_slot = find_nearest_video_slot(duplicate_items, "new-copy", "V1", 2.0, 2.0, 10.0)
if duplicate_slot is None or abs(duplicate_slot - 2.0) > 0.001:
    raise AssertionError(f"Copied clip could not occupy the adjacent free slot: {duplicate_slot}")
if video_lane_overlaps(duplicate_items, "original", "V1", 0.0, 2.0):
    raise AssertionError("A clip must not collide with itself when checking its own placement")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    still = root / "still.png"
    Image.new("RGB", (160, 120), (30, 90, 160)).save(still)

    gif = root / "motion.gif"
    Image.new("RGB", (160, 120), (220, 30, 30)).save(
        gif, save_all=True,
        append_images=[Image.new("RGB", (160, 120), (20, 210, 70))],
        duration=[150, 150], loop=0, optimize=False,
    )
    if probe_duration(gif) < 0.25:
        raise AssertionError("GIF duration detection failed")

    source_video = root / "source.mp4"
    made = subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-loop", "1", "-i", str(still), "-t", "1.2",
         "-vf", "fps=10,format=yuv420p", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", str(source_video)],
        capture_output=True,
    )
    if made.returncode:
        raise RuntimeError(made.stderr.decode(errors="replace"))

    tone = root / "tone.wav"
    made = subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
         "-c:a", "pcm_s16le", str(tone)],
        capture_output=True,
    )
    if made.returncode:
        raise RuntimeError(made.stderr.decode(errors="replace"))
    waveform = audio_waveform(tone, 0.0, 1.0)
    if not waveform or max(waveform) <= 0:
        raise AssertionError("Audio waveform extraction returned no signal")

    source_with_audio = root / "source-with-audio.mp4"
    muxed = subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-i", str(source_video), "-i", str(tone), "-map", "0:v:0", "-map", "1:a:0",
         "-c:v", "copy", "-c:a", "aac", "-shortest", str(source_with_audio)],
        capture_output=True,
    )
    if muxed.returncode:
        raise RuntimeError(muxed.stderr.decode(errors="replace"))

    output = root / "studio-smoke.mp4"
    clips = [
        {"name": "GIF V1", "path": gif, "kind": "image", "start": 0.0,
         "end": 0.8, "timeline_start": 0.0, "track": "V1", "fade_in": 0.15, "fade_out": 0.15},
        {"name": "Video V1", "path": source_with_audio, "kind": "video", "start": 0.0,
         "end": 0.7, "timeline_start": 0.8, "track": "V1", "fade_in": 0.1, "fade_out": 0.1, "keep_source_audio": True, "source_volume": 0.4},
        {"name": "Overlay V2", "path": still, "kind": "image", "start": 0.0,
         "end": 0.3, "timeline_start": 0.5, "track": "V2", "fade_in": 0.1, "fade_out": 0.1, "overlay_scale": 0.35, "overlay_x": 80, "overlay_y": 20, "overlay_opacity": 0.8},
    ]
    audio = [
        {"name": "A1", "path": tone, "start": 0.0, "end": 1.8,
         "timeline_start": 0.0, "track": "A1", "volume": 0.25,
         "fade_in": 0.1, "fade_out": 0.1},
        {"name": "A2", "path": tone, "start": 0.0, "end": 0.7,
         "timeline_start": 0.2, "track": "A2", "volume": 0.1,
         "fade_in": 0.1, "fade_out": 0.1},
    ]
    render_timeline(clips, audio, output, (360, 640), 10, 27)
    probe = subprocess.run([ffmpeg, "-i", str(output)], capture_output=True, text=True)
    metadata = probe.stderr
    if "Video:" not in metadata or "Audio:" not in metadata:
        raise AssertionError("Output MP4 is missing video or audio stream")
    decoded = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(output), "-f", "null", "-"],
        capture_output=True,
    )
    if decoded.returncode:
        raise AssertionError(decoded.stderr.decode(errors="replace"))
    if output.stat().st_size < 1000:
        raise AssertionError("Output MP4 is unexpectedly small")
    if probe_duration(output) < 1.7:
        raise AssertionError("Timeline was cut off before the longer audio clip ended")
    print(f"PASS: waveform + {output.stat().st_size} bytes; V1 + V2 + A1 + A2 + GIF + video with source audio + photo; decode OK")
