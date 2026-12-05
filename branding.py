"""Optional, user-controlled AI MEDIA PRO brand watermark for images and video."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Optional

from PIL import Image, ImageOps, ImageSequence

BRAND_LOGO_PATH = Path(__file__).resolve().parent / "assets" / "uveren_i_gotov.jpg"


def load_brand_logo() -> Image.Image:
    """Load the original project emblem without changing its proportions."""
    if not BRAND_LOGO_PATH.is_file():
        raise FileNotFoundError(f"Файл фирменной эмблемы не найден: {BRAND_LOGO_PATH}")
    with Image.open(BRAND_LOGO_PATH) as source:
        return ImageOps.exif_transpose(source).convert("RGBA")


def overlay_brand_logo(
    frame: Image.Image,
    logo: Optional[Image.Image] = None,
    *,
    width_ratio: float = 0.20,
    margin_ratio: float = 0.025,
) -> Image.Image:
    """Place the complete emblem, unchanged in appearance, at bottom-right."""
    emblem = logo.copy() if logo is not None else load_brand_logo()
    canvas = frame.convert("RGBA")
    width, height = canvas.size
    max_width = max(1, int(width * width_ratio))
    max_height = max(1, int(height * 0.13))
    emblem.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)
    margin_x = max(8, int(width * margin_ratio))
    margin_y = max(8, int(height * margin_ratio))
    position = (max(0, width - emblem.width - margin_x),
                max(0, height - emblem.height - margin_y))
    canvas.alpha_composite(emblem, position)
    return canvas.convert("RGB")


def apply_brand_watermark(image_bytes: bytes) -> bytes:
    """Apply the optional emblem to a still image or every frame of an animated GIF."""
    if not image_bytes:
        raise ValueError("Получен пустой файл изображения.")
    with Image.open(BytesIO(image_bytes)) as source:
        image_format = (source.format or "PNG").upper()
        logo = load_brand_logo()
        is_animated_gif = image_format == "GIF" and getattr(source, "n_frames", 1) > 1

        if is_animated_gif:
            frames = []
            durations = []
            for frame in ImageSequence.Iterator(source):
                rgba = frame.convert("RGBA")
                frames.append(overlay_brand_logo(rgba, logo))
                durations.append(frame.info.get("duration", source.info.get("duration", 100)))
            output = BytesIO()
            frames[0].save(
                output,
                format="GIF",
                save_all=True,
                append_images=frames[1:],
                duration=durations,
                loop=source.info.get("loop", 0),
                disposal=2,
                optimize=False,
            )
            return output.getvalue()

        frame = ImageOps.exif_transpose(source).convert("RGBA")
        result = overlay_brand_logo(frame, logo)
        output = BytesIO()
        if image_format in ("JPEG", "JPG"):
            result.save(output, format="JPEG", quality=94, optimize=True)
        elif image_format == "WEBP":
            result.save(output, format="WEBP", quality=94, method=6)
        else:
            result.save(output, format="PNG", optimize=True)
        return output.getvalue()
