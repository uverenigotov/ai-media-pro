# Publishing preview entrypoint (legacy test harness)

The canonical development branch for Publishing is:

`feature/ai-media-pro-integrated-publishing`

The actual integrated Publishing interface is called from the existing
`smm_planner_pro_vmf.py` navigation menu. It is not necessary to create a
second Streamlit application to use that integrated interface.

## About `publishing_preview.py`

This file is retained only as an isolated smoke-test entrypoint. It uses its
own SQLite database and media directory and is not the production interface.

**Do not create a new Streamlit app from this file. Do not change the settings
of the existing AI MEDIA PRO app based only on this document.** The existing
app must first be confirmed to run the canonical branch and the
`smm_planner_pro_vmf.py` main file before branch changes can appear there.

## Safety boundaries

- This preview entrypoint is not the production publishing workflow.
- It stores test data separately from the main planner.
- Real social publishing is disabled.
- Streamlit Community Cloud storage may be ephemeral.
- Do not upload confidential or irreplaceable files.
