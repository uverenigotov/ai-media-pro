"""OpenAI GPT Image integration for AI MEDIA PRO.

This module only calls the OpenAI API when the user explicitly confirms a
billable generation in the Streamlit interface. ChatGPT subscription access
and API billing are separate.
"""
from __future__ import annotations

import base64
from datetime import datetime
from pathlib import Path
from typing import Any, Union
from uuid import uuid4

from openai import OpenAI


def generate_image(
    *,
    api_key: str,
    prompt: str,
    model: str = "gpt-image-2.6-flare",
    size: str = "1024x1024",
    quality: str = "medium",
    output_dir: Union[str, Path] = "generated_media",
) -> tuple[bytes, str, Any]:
    """Generate one image and save a local copy. Returns (bytes, filename, usage)."""
    if not api_key or not api_key.strip():
        raise ValueError("Не задан OPENAI_API_KEY.")
    if not prompt or not prompt.strip():
        raise ValueError("Опишите изображение перед генерацией.")

    client = OpenAI(api_key=api_key.strip())
    result = client.images.generate(
        model=model,
        prompt=prompt.strip(),
        n=1,
        size=size,
        quality=quality,
        output_format="png",
    )

    if not result.data or not result.data[0].b64_json:
        raise RuntimeError("API не вернуло файл изображения.")

    image_bytes = base64.b64decode(result.data[0].b64_json)
    target_dir = Path(output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"ai_media_pro_{timestamp}_{uuid4().hex[:8]}.png"
    (target_dir / filename).write_bytes(image_bytes)
    return image_bytes, filename, getattr(result, "usage", None)
