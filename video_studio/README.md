# AI MEDIA PRO — Video Studio (isolated MVP)

Separate browser-based editor for combining Canva-exported MP4 clips, other video files, animated GIFs and still images into one MP4.

## Current MVP

- Multiple video clips: MP4, MOV, M4V, MKV, WEBM.
- Animated GIF and still images: GIF, PNG, JPG/JPEG, WEBP.
- Per-video trim in/out points.
- Clip order by position number.
- Fit to vertical 9:16, horizontal 16:9 or square 1:1, HD and Full HD.
- 24/25/30 FPS.
- Simple fade-to-black transitions between segments.
- Optional music track with volume and fade in/out.
- H.264 MP4 export and browser preview/download.
- Does not automatically save source files to the existing media library.

## Run locally

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r video_studio/requirements.txt
.\.venv\Scripts\python.exe -m streamlit run video_studio/app.py
```

## Streamlit Community Cloud

- Repository: `uverenigotov/ai-media-pro`
- Branch: `feature/video-studio-isolated` (preview only until approved)
- Main file: `video_studio/app.py`
- Requirements file: `video_studio/requirements.txt`

## Isolation and safety

- Separate directory, entry point and dependency file.
- Does not import or modify `smm_planner_pro_vmf.py`, `media_library.py` or `video_engine/app.py`.
- Does not change the existing Windows Video Engine Lite 1.0.3 package.
- Does not use paid generation APIs, Canva credentials, OAuth secrets or social publishing.
- Canva MP4 is exported by the user and uploaded to this editor manually.
- Uploads and output are held in temporary session storage; Streamlit Cloud storage is ephemeral. Download finished MP4s before leaving/restarting the app.

## MVP limitations

- Transition is fade-to-black/fade-in, not a true overlapping crossfade yet.
- No multi-track timeline, title animation, keyframes, color grading or captions yet.
- No guaranteed 4K export in this first version; HD/Full HD are the supported presets.
- No direct Canva REST video-generation API is assumed or used.
