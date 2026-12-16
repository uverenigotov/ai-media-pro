from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw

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


# Export regression: read the actual presets from app.py without importing the Streamlit UI.
import ast
app_tree = ast.parse((Path(__file__).with_name("app.py")).read_text(encoding="utf-8"))
formats_node = next(
    node.value
    for node in app_tree.body
    if isinstance(node, ast.Assign)
    and any(isinstance(target, ast.Name) and target.id == "FORMATS" for target in node.targets)
)
formats = ast.literal_eval(formats_node)
# Instagram export choices must be explicit, dimension-labelled, and easy to select.
if list(formats)[0] != "Instagram Reels / Stories — 9:16 — Full HD (1080×1920)":
    raise AssertionError("The recommended Instagram Reels Full HD preset must be the default")
if formats.get("Instagram Reels / Stories — 9:16 — Full HD (1080×1920)") != (1080, 1920):
    raise AssertionError("Instagram Reels / Stories Full HD dimensions are incorrect")
if formats.get("Instagram лента — 4:5 — Full HD (1080×1350)") != (1080, 1350):
    raise AssertionError("Instagram Feed 4:5 Full HD dimensions are incorrect")
required_ratios = {(9, 16), (4, 5), (16, 9), (1, 1)}
actual_ratios = {
    (width // __import__("math").gcd(width, height),
     height // __import__("math").gcd(width, height))
    for width, height in formats.values()
}
if not required_ratios.issubset(actual_ratios):
    raise AssertionError(f"Missing standard aspect ratios: {required_ratios - actual_ratios}")
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    landscape = root / "landscape-corners.png"
    pattern = Image.new("RGB", (320, 180), (80, 80, 80))
    draw = ImageDraw.Draw(pattern)
    draw.rectangle((0, 0, 39, 39), fill=(255, 0, 0))
    draw.rectangle((280, 0, 319, 39), fill=(0, 255, 0))
    draw.rectangle((0, 140, 39, 179), fill=(0, 0, 255))
    draw.rectangle((280, 140, 319, 179), fill=(255, 255, 0))
    pattern.save(landscape)

    for index, (label, dimensions) in enumerate(formats.items()):
        width, height = dimensions
        export = root / f"preset-{index}.mp4"
        render_timeline(
            [{
                "name": label, "path": landscape, "kind": "image",
                "start": 0.0, "end": 1.0, "timeline_start": 0.0,
                "track": "V1", "fade_in": 0.0, "fade_out": 0.0,
            }],
            [], export, dimensions, 1, 35,
        )
        probe = subprocess.run([ffmpeg, "-i", str(export)], capture_output=True, text=True)
        if f"{width}x{height}" not in probe.stderr:
            raise AssertionError(
                f"{label}: expected exact {width}x{height}; got {probe.stderr[-1200:]}"
            )
        preview = root / f"preset-{index}.png"
        decoded = subprocess.run(
            [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
             "-i", str(export), "-frames:v", "1", str(preview)],
            capture_output=True,
        )
        if decoded.returncode:
            raise AssertionError(decoded.stderr.decode(errors="replace"))
        frame = Image.open(preview).convert("RGB")
        scale = min(width / 320, height / 180)
        left = (width - int(320 * scale)) // 2
        top = (height - int(180 * scale)) // 2
        samples = [
            (left + int(20 * scale), top + int(20 * scale), (255, 0, 0)),
            (left + int(300 * scale), top + int(20 * scale), (0, 255, 0)),
            (left + int(20 * scale), top + int(160 * scale), (0, 0, 255)),
            (left + int(300 * scale), top + int(160 * scale), (255, 255, 0)),
        ]
        for px, py, expected in samples:
            actual = frame.getpixel((px, py))
            if sum(abs(actual[channel] - expected[channel]) for channel in range(3)) > 100:
                raise AssertionError(
                    f"{label}: source corner was cropped/lost at {(px, py)}: {actual}"
                )
        print(f"PASS preset: {label} -> {width}x{height}; source corners retained")

    # Reverse orientation: a portrait source must fit completely into a landscape canvas.
    portrait = root / "portrait-corners.png"
    portrait_pattern = Image.new("RGB", (180, 320), (80, 80, 80))
    portrait_draw = ImageDraw.Draw(portrait_pattern)
    portrait_draw.rectangle((0, 0, 29, 29), fill=(255, 0, 0))
    portrait_draw.rectangle((150, 0, 179, 29), fill=(0, 255, 0))
    portrait_draw.rectangle((0, 290, 29, 319), fill=(0, 0, 255))
    portrait_draw.rectangle((150, 290, 179, 319), fill=(255, 255, 0))
    portrait_pattern.save(portrait)
    reverse_output = root / "portrait-in-landscape.mp4"
    reverse_size = (1280, 720)
    render_timeline(
        [{
            "name": "Portrait source", "path": portrait, "kind": "image",
            "start": 0.0, "end": 1.0, "timeline_start": 0.0,
            "track": "V1", "fade_in": 0.0, "fade_out": 0.0,
        }],
        [], reverse_output, reverse_size, 1, 35,
    )
    reverse_preview = root / "portrait-in-landscape.png"
    decoded = subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-i", str(reverse_output), "-frames:v", "1", str(reverse_preview)],
        capture_output=True,
    )
    if decoded.returncode:
        raise AssertionError(decoded.stderr.decode(errors="replace"))
    frame = Image.open(reverse_preview).convert("RGB")
    scale = min(reverse_size[0] / 180, reverse_size[1] / 320)
    left = (reverse_size[0] - int(180 * scale)) // 2
    top = (reverse_size[1] - int(320 * scale)) // 2
    for px, py, expected in [
        (left + int(15 * scale), top + int(15 * scale), (255, 0, 0)),
        (left + int(165 * scale), top + int(15 * scale), (0, 255, 0)),
        (left + int(15 * scale), top + int(305 * scale), (0, 0, 255)),
        (left + int(165 * scale), top + int(305 * scale), (255, 255, 0)),
    ]:
        actual = frame.getpixel((px, py))
        if sum(abs(actual[channel] - expected[channel]) for channel in range(3)) > 100:
            raise AssertionError(f"Portrait source corner lost in landscape output: {actual}")
    print("PASS reverse orientation: portrait source fully contained in 16:9 export")

    # Actual video-source regression: fit a landscape MP4 into a 9:16 canvas.
    source_video = root / "landscape-corners.mp4"
    made = subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-loop", "1", "-framerate", "10", "-i", str(landscape),
         "-t", "1", "-vf", "fps=10,format=yuv420p",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source_video)],
        capture_output=True,
    )
    if made.returncode:
        raise RuntimeError(made.stderr.decode(errors="replace"))
    portrait_size = next(size for size in formats.values() if size == (720, 1280))
    video_output = root / "landscape-video-in-portrait.mp4"
    render_timeline(
        [{
            "name": "Landscape video", "path": source_video, "kind": "video",
            "start": 0.0, "end": 1.0, "timeline_start": 0.0,
            "track": "V1", "fade_in": 0.0, "fade_out": 0.0,
            "keep_source_audio": False,
        }],
        [], video_output, portrait_size, 10, 35,
    )
    video_probe = subprocess.run(
        [ffmpeg, "-i", str(video_output)], capture_output=True, text=True
    )
    if f"{portrait_size[0]}x{portrait_size[1]}" not in video_probe.stderr:
        raise AssertionError("Video source export did not preserve the selected 9:16 dimensions")
    video_preview = root / "landscape-video-in-portrait.png"
    decoded = subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-i", str(video_output), "-frames:v", "1", str(video_preview)],
        capture_output=True,
    )
    if decoded.returncode:
        raise AssertionError(decoded.stderr.decode(errors="replace"))
    frame = Image.open(video_preview).convert("RGB")
    scale = min(portrait_size[0] / 320, portrait_size[1] / 180)
    left = (portrait_size[0] - int(320 * scale)) // 2
    top = (portrait_size[1] - int(180 * scale)) // 2
    for px, py, expected in [
        (left + int(20 * scale), top + int(20 * scale), (255, 0, 0)),
        (left + int(300 * scale), top + int(20 * scale), (0, 255, 0)),
        (left + int(20 * scale), top + int(160 * scale), (0, 0, 255)),
        (left + int(300 * scale), top + int(160 * scale), (255, 255, 0)),
    ]:
        actual = frame.getpixel((px, py))
        if sum(abs(actual[channel] - expected[channel]) for channel in range(3)) > 110:
            raise AssertionError(f"Landscape video source corner lost in 9:16 export: {actual}")
    print("PASS video source: all four landscape corners retained in exact 9:16 MP4")


# Portrait fill regression: a landscape container with portrait content should
# export as a true vertical frame without preserving the black side bars.
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    landscape = root / "pillarboxed-source.png"
    source = Image.new("RGB", (320, 180), (70, 70, 70))
    draw = ImageDraw.Draw(source)
    draw.rectangle((0, 0, 39, 39), fill=(255, 0, 0))
    draw.rectangle((280, 0, 319, 39), fill=(0, 255, 0))
    draw.rectangle((0, 140, 39, 179), fill=(0, 0, 255))
    draw.rectangle((280, 140, 319, 179), fill=(255, 255, 0))
    source.save(landscape)
    output = root / "portrait-cover.mp4"
    render_timeline(
        [{
            "name": "Pillarboxed portrait", "path": landscape, "kind": "image",
            "start": 0.0, "end": 1.0, "timeline_start": 0.0,
            "track": "V1", "fade_in": 0.0, "fade_out": 0.0,
        }],
        [], output, (360, 640), 10, 35, fit_mode="cover",
    )
    probe = subprocess.run([ffmpeg, "-i", str(output)], capture_output=True, text=True)
    if "360x640" not in probe.stderr:
        raise AssertionError("Portrait cover export is not 360x640")
    frame_path = root / "portrait-cover.png"
    decoded = subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-i", str(output), "-frames:v", "1", str(frame_path)],
        capture_output=True,
    )
    if decoded.returncode:
        raise AssertionError(decoded.stderr.decode(errors="replace"))
    frame = Image.open(frame_path).convert("RGB")
    pixels = list(frame.getdata())
    marker_checks = [
        lambda p: p[0] > 180 and p[1] < 80 and p[2] < 80,
        lambda p: p[1] > 180 and p[0] < 80 and p[2] < 80,
        lambda p: p[2] > 180 and p[0] < 80 and p[1] < 80,
        lambda p: p[0] > 180 and p[1] > 180 and p[2] < 80,
    ]
    for marker in marker_checks:
        if any(marker(pixel) for pixel in pixels):
            raise AssertionError("A landscape side-corner marker remained in portrait cover output")
    print("PASS portrait cover: exact 9:16 dimensions and side bars/corner markers cropped")
