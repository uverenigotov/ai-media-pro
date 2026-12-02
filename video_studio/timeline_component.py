# -*- coding: utf-8 -*-
"""Interactive horizontal timeline component for Video Studio."""
from pathlib import Path
import streamlit as st

_ROOT = Path(__file__).parent / "timeline_component"
_HTML = (_ROOT / "index.html").read_text(encoding="utf-8")
_CSS = (_ROOT / "style.css").read_text(encoding="utf-8")
_JS = (_ROOT / "main.js").read_text(encoding="utf-8")

_timeline = st.components.v2.component(
    name="ai_media_pro_horizontal_timeline",
    html=_HTML,
    css=_CSS,
    js=_JS,
)


def timeline_editor(items, *, key="video_studio_horizontal_timeline"):
    initial = [
        {"id": item["id"], "timeline_start": float(item["timeline_start"])}
        for item in items
    ]
    return _timeline(
        data={"items": items},
        default={"positions": initial},
        on_positions_change=lambda: None,
        key=key,
        width="stretch",
        height=330,
    )
