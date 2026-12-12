"""AI MEDIA PRO Video Studio page."""
from pathlib import Path
import runpy

APP = Path(__file__).resolve().parents[1] / "video_studio" / "app.py"
runpy.run_path(str(APP), run_name="__main__")
