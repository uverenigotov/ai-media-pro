import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from media_library import (
    ensure_media_schema,
    save_asset_bytes,
    list_media_assets,
    get_media_asset,
    read_media_asset,
    build_video_handoff_zip,
    copy_legacy_assets_to_external,
    import_external_image_bytes,
    get_external_media_source,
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

    def test_external_storage_and_legacy_copy(self):
        payload = b"external-media-bytes"
        external = self.root / "external-media"
        with patch.dict(os.environ, {"AI_MEDIA_PRO_MEDIA_DIR": str(external)}):
            saved = save_asset_bytes(
                self.db, self.root, payload,
                original_name="external.png",
                mime_type="image/png",
            )
            self.assertEqual((external / saved["stored_name"]).read_bytes(), payload)
            self.assertEqual(read_media_asset(self.root, saved), payload)
            self.assertTrue(saved["relative_path"].startswith("media_library/assets/"))

        # Legacy assets remain readable and can be copied without deleting originals.
        with patch.dict(os.environ, {}, clear=True):
            legacy = save_asset_bytes(
                self.db, self.root, b"legacy-bytes",
                original_name="legacy.png",
                mime_type="image/png",
            )
            legacy_file = self.root / legacy["relative_path"]
            self.assertTrue(legacy_file.is_file())

        with patch.dict(os.environ, {"AI_MEDIA_PRO_MEDIA_DIR": str(external)}):
            result = copy_legacy_assets_to_external(self.root)
            self.assertGreaterEqual(result["copied"], 1)
            self.assertEqual(read_media_asset(self.root, legacy), b"legacy-bytes")
            self.assertTrue(legacy_file.is_file(), "Migration must preserve original files")

    def test_external_import_is_deduplicated_and_keeps_remote_origin(self):
        payload = b"same-yandex-image-bytes"
        first = import_external_image_bytes(
            self.db, self.root, payload,
            original_name="first.png",
            mime_type="image/png",
            provider="Яндекс Диск",
            remote_path="Проекты/first.png",
            remote_modified="2026-12-05T10:00:00+03:00",
            remote_size=len(payload),
        )
        second = import_external_image_bytes(
            self.db, self.root, payload,
            original_name="copy.png",
            mime_type="image/png",
            provider="Яндекс Диск",
            remote_path="Проекты/copy.png",
            remote_size=len(payload),
        )
        self.assertFalse(first["already_imported"])
        self.assertTrue(second["already_imported"])
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(len(list_media_assets(self.db)), 1)
        source = get_external_media_source(self.db, first["id"], "Яндекс Диск")
        self.assertEqual(source["remote_path"], "Проекты/copy.png")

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
