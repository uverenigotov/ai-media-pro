# AI MEDIA PRO — Video Studio (isolated multi-track MVP)

A separate Streamlit browser editor with a real FFmpeg render pipeline for layered video and audio. Current UI version: 1.4.5.

This revision includes the latest upload-session deduplication fix so deleting a clip does not cause the uploader to re-add it on rerun.

## Current implementation

- **V1** — primary video/image/GIF lane with trim in/out and timeline placement.
- **V2** — picture-in-picture / overlay lane with adjustable overlay size, timeline placement and trim.
- **A1 / A2** — two independent audio lanes with timeline placement, trim, individual volume, fade-in and fade-out.
- Optional original audio from each video clip, with an independent keep/mute switch and volume control.
- Interactive timeline: drag clips left/right to change their actual start time; drag the left/right trim grips on both video and audio clips to set source in/out points; drag video clips vertically between V1/V2 and audio clips between A1/A2. Audio trim is independent from video duration.
- Video clips cannot overlap other clips on the same video lane. During drag, the editor finds the nearest available gap and clamps the clip to it; server-side validation rejects accidental overlaps as a second safeguard. V1 and V2 may overlap intentionally as separate compositing layers. Audio clips on A1/A2 may overlap for mixing.
- Click the timeline ruler to place the playhead; select a clip and press S or use the split command to cut it at the playhead. Right-click a clip for Split, Copy, Duplicate and Delete. Ctrl+C / Ctrl+V copies and pastes at the playhead; Ctrl+D duplicates after the source. Delete removes only the selected clip segment and leaves a gap; Ctrl+Z undo is not yet implemented.
- Optional audio waveform preview for A1/A2 files and source-video audio, decoded locally through FFmpeg.
- Numeric start-time and source in/out controls remain available for precise placement; V1/V2 lane selection is exposed in the expanded clip settings; vertical drag updates the lane selector in the clip settings.
- A dedicated visible section with simple horizontal per-clip fade-in/fade-out sliders (0–3 seconds) for video and audio, applied during MP4 rendering. V2 fades through alpha; V1 fades to/from black.
- Large responsive MP4 preview of the current timeline before final export; stale previews are marked when edit settings change.
- MP4 H.264 final export, browser preview and download.
- Output presets: vertical 9:16, portrait 4:5, horizontal 16:9 and square 1:1, HD, Full HD and 4K UHD; 24/25/30 FPS.
- Frame handling is selectable: fill the selected output (crop excess edges, useful for portrait exports) or contain the complete source (add padding without cropping).
- GIF and still-image sources can be mixed with video clips. Still images have an extendable source duration (up to 24 hours); drag the right edge to lengthen their display time without stretching the image.
- Every timeline instance has a unique ID, independent of the source file hash. Identical images/videos can be placed multiple times and edited/deleted independently.
- Select a clip and use Ctrl+C / Ctrl+V to copy and paste at the playhead, Ctrl+D to duplicate immediately after the source, or the timeline toolbar/context menu. Duplicates inherit clip settings but can be moved, trimmed and deleted independently.
- Smoke test renders V1 + V2 + A1 + A2 and decodes the resulting MP4.

## Current interaction limits

- Horizontal drag changes timeline_start; vertical drag changes the compatible lane (V1/V2 for video, A1/A2 for audio). Still-image clips can be extended by dragging their right trim handle; their display duration is not tied to the image file metadata. The component highlights the target lane and prevents video/audio cross-type drops. Video clips are constrained to non-overlapping free intervals within each individual video lane; server-side validation also blocks collisions. V1/V2 remain independently compositable, and audio clips can overlap for mixing. Both position and lane are synchronized to clip settings and FFmpeg export. Audio waveform previews are opt-in.
- Preview is displayed in a large responsive player and generated on demand by FFmpeg at reduced resolution. It is not a live frame-accurate playback monitor; update it after edits to review the current montage.
- Source video audio can be retained or muted per clip; use A1/A2 for additional music and effects.
- V2 overlays support percentage-based x/y placement, size and opacity; keyframe animation is a future improvement.
- Visual and audio fade-in/fade-out are applied in both the generated preview and final export. No flash, blur or clip-to-clip transition effects are included.
- This is an incremental MVP; run the smoke test before treating a build as verified.

## Run locally

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r video_studio/requirements.txt
.\.venv\Scripts\python.exe -m streamlit run video_studio/app.py
```

## Streamlit Community Cloud

- Repository: `uverenigotov/ai-media-pro`
- Branch: `feature/video-studio-isolated` (isolated preview branch)
- Main file: `video_studio/app.py`
- App-specific dependencies: `video_studio/requirements.txt`

## Isolation and safety

- Separate directory, entry point and dependency file.
- Does not import or modify `smm_planner_pro_vmf.py`, `media_library.py` or `video_engine/app.py`.
- Does not change the existing Windows Video Engine Lite package.
- No paid generation APIs, Canva credentials, OAuth secrets or social publishing.
- Uploads and outputs use temporary session storage; download finished MP4 files before leaving or restarting the app.
