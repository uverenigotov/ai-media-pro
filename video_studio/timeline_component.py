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


def timeline_editor(items, *, playhead=0.0, selected_id=None, clipboard_id=None, key="video_studio_horizontal_timeline"):
    return _timeline(
        data={"items": items, "playhead": playhead, "selected_id": selected_id, "clipboard_id": clipboard_id},
        on_moved_change=lambda: None,
        on_trimmed_change=lambda: None,
        on_split_change=lambda: None,
        on_deleted_change=lambda: None,
        on_playhead_change=lambda: None,
        on_selected_change=lambda: None,
        on_copied_change=lambda: None,
        on_pasted_change=lambda: None,
        on_duplicated_change=lambda: None,
        key=key,
        width="stretch",
        height=330,
    )
