"""AI MEDIA PRO Video Engine Lite page."""
from pathlib import Path
import runpy

APP = Path(__file__).resolve().parents[1] / "video_engine" / "app.py"
runpy.run_path(str(APP), run_name="__main__")
