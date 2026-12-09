# Canva AI Video Workflow for AI MEDIA PRO

Status: first-stage integration design. This document describes the supported workflow; it does not claim that the Streamlit app can call Canva AI video generation directly.

## Goal

Use Canva AI as an upstream source of generated video footage while keeping AI MEDIA PRO as the content workspace and Video Engine Lite as the finishing/export stage.

## Confirmed integration boundary

- Canva's remote MCP is available to connected AI assistants, including ChatGPT, and supports AI video creation in the assistant workflow.
- Canva's published REST generation API documentation currently describes design and image generation. It does not document a video-generation REST job endpoint.
- Therefore, the current ChatGPT Canva MCP connection must not be represented as credentials or an API connection available to the Streamlit application.
- Do not automate Canva's website UI, scrape private pages, reuse ChatGPT connector credentials, or store Canva session cookies/tokens in AI MEDIA PRO.
- A future direct backend integration requires a separately registered Canva developer integration, user-authorized OAuth, verified scopes, and a documented supported endpoint for the required operation. Do not assume video generation is available through REST until Canva documents it.

## Supported workflow now

1. **Brief in AI MEDIA PRO** — prepare the concept, audience, platform, aspect ratio, duration, brand facts, visual references, and restrictions.
2. **Generate through ChatGPT + Canva MCP** — the user asks the connected assistant to create the clip. The assistant selects a Canva production guide, prepares the storyboard, presents any required AI-limit notice, and waits for explicit approval before starting a non-H3 Max generation.
3. **Review in Canva** — the generated clip is saved to Canva Projects. The user can open it in Canva, make edits, and export an MP4.
4. **Import into AI MEDIA PRO** — the user downloads the MP4 and adds it to the media library. Preserve the original and record source/provider, generation date, prompt/brief, aspect ratio, duration, and rights/consent notes.
5. **Finish in Video Engine Lite** — use the existing photo/GIF montage workflow for image-based videos. A future video-clip ingest feature is required before claiming that arbitrary Canva MP4 clips can be mixed and edited inside Video Engine Lite.
6. **Publish manually** — no automatic social publishing without a separate explicit confirmation and a supported platform integration.

## Data contract for a future Canva MP4 asset

Recommended metadata fields:

- provider: canva_mcp
- asset_type: generated_video
- source_project_url: optional Canva project URL
- source_prompt: text brief / prompt
- generation_model: only if returned by Canva
- generated_at: timestamp
- duration_seconds: measured from the exported file
- width, height, fps: measured from the exported file
- mime_type: video/mp4
- rights_confirmed: user-supplied confirmation state; never infer it
- local_path or media-library asset ID: assigned by AI MEDIA PRO

Never store OAuth access tokens, refresh tokens, session cookies, or private Canva connector credentials in this metadata.

## Next implementation stages

### Stage 1 — workflow handoff
- Add a Canva AI video brief builder to the Streamlit interface.
- Export a copyable prompt/production brief.
- Add a clear handoff instruction: generate in ChatGPT with the connected Canva tool, then export MP4 from Canva.
- Do not claim one-click generation from Streamlit.

### Stage 2 — MP4 ingestion
- Add MP4 as a supported media-library asset with metadata and duplicate-safe content hashing.
- Validate files with FFmpeg/ffprobe and preserve originals.
- Do not yet claim mixed-timeline editing until the renderer supports video clips.

### Stage 3 — Video Engine clip support
- Add video clips to the timeline alongside still images and animated GIFs.
- Preserve source audio only when selected; support mute/replace/music mix.
- Add trim, fit/crop, transitions, title/logo overlays, and target export settings.
- Verify with automated tests for video/audio streams and FFmpeg decode.

### Stage 4 — optional direct Canva REST integration
- Re-evaluate only after Canva publishes a supported endpoint for the exact required action and the user registers/authorizes an integration.
- Keep OAuth secrets server-side and out of GitHub.
- Obtain explicit user approval before any operation that consumes Canva AI allowance.

## Non-negotiable project constraints

- No paid generation/API calls without explicit approval for that specific run.
- No silent Canva AI allowance consumption.
- No changes to SMM Planner Pro's working text-generation path.
- No changes to the existing Windows Video Engine Lite 1.0.3 package.
- Keep Video Engine Lite separate from SMM Planner Pro and the main interface until integration is verified.
- Keep manual publication as the default.