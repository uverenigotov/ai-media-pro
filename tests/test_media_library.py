import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from media_library import (
    ensure_media_schema,
    save_asset_bytes,
    list_media_assets,
    get_media_asset,
    read_media_asset,
    build_video_handoff_zip,
)


class MediaLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = self.root / "test.sqlite3"
        ensure_media_schema(self.db, self.root)

    def tearDown(self):
        self.temp.cleanup()

    def test_save_list_read_and_handoff(self):
        payload = b"unit-test-image-bytes"
        saved = save_asset_bytes(
            self.db,
            self.root,
            payload,
            original_name="scene.png",
            mime_type="image/png",
            source="unit-test",
            prompt="A test scene",
        )

        listed = list_media_assets(self.db)
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["id"], saved["id"])
        self.assertEqual(read_media_asset(self.root, saved), payload)
        self.assertEqual(get_media_asset(self.db, saved["id"])["prompt"], "A test scene")

        package = build_video_handoff_zip(self.db, self.root, [saved["id"]])
        with zipfile.ZipFile(__import__("io").BytesIO(package)) as archive:
            names = archive.namelist()
            self.assertIn("manifest.json", names)
            self.assertIn("IMPORT_README_RU.txt", names)
            self.assertIn("assets/scene_01.png", names)
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            self.assertEqual(manifest["assets"][0]["asset_id"], saved["id"])
            self.assertEqual(archive.read("assets/scene_01.png"), payload)

    def test_rejects_unsupported_mime(self):
        with self.assertRaises(ValueError):
            save_asset_bytes(
                self.db, self.root, b"not-image",
                original_name="payload.bin",
                mime_type="application/octet-stream",
            )

    def test_rejects_empty_selection_for_handoff(self):
        with self.assertRaises(ValueError):
            build_video_handoff_zip(self.db, self.root, [])


if __name__ == "__main__":
    unittest.main()
