from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path


class PublishingUiSmokeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_path = self.root / "publishing.sqlite3"
        self.media_dir = self.root / "publishing_media"
        os.environ["PUBLISHING_DB_PATH"] = str(self.db_path)
        os.environ["PUBLISHING_MEDIA_DIR"] = str(self.media_dir)
        os.environ["PUBLISHING_TIMEZONE"] = "Europe/Moscow"

        # AppTest executes this tiny entry point through Streamlit's real
        # script runner while keeping all database/media writes in temp storage.
        self.app_script = self.root / "app.py"
        self.app_script.write_text(
            "from pathlib import Path\n"
            "import pandas as pd\n"
            "from publishing.integrated_ui import render_publications_ui\n"
            f"root = Path({str(self.root)!r})\n"
            "render_publications_ui(root, root / 'main.sqlite3', pd.DataFrame())\n",
            encoding="utf-8",
        )

    def tearDown(self):
        os.environ.pop("PUBLISHING_DB_PATH", None)
        os.environ.pop("PUBLISHING_MEDIA_DIR", None)
        os.environ.pop("PUBLISHING_TIMEZONE", None)
        self.temp.cleanup()

    def test_ui_renders_safe_mode_and_schedule_controls(self):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_file(str(self.app_script), default_timeout=20).run()
        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
        self.assertTrue(any("Безопасный режим" in item.value for item in app.warning))
        self.assertTrue(any("Публикации и Рассылка" in item.value for item in app.subheader))

        schedule_mode = next(
            item for item in app.radio if item.label == "Режим"
        )
        schedule_mode.set_value("Запланировать").run()
        self.assertEqual(len(app.exception), 0, [item.message for item in app.exception])
        self.assertTrue(any(item.label == "Дата публикации" for item in app.date_input))
        self.assertTrue(any(item.label == "Время публикации" for item in app.time_input))
        self.assertTrue(self.db_path.is_file())
        self.assertTrue(self.media_dir.parent.is_dir())


if __name__ == "__main__":
    unittest.main()
