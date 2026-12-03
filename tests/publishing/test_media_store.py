import io
import tempfile
import unittest
from pathlib import Path

from publishing.media_store import resolve_media_path, save_upload


class MediaStoreTests(unittest.TestCase):
    def test_saves_valid_mp4_signature_atomically(self):
        payload = bytes.fromhex("000000186674797069736f6d") + b"demo-video"
        with tempfile.TemporaryDirectory() as root:
            result = save_upload(io.BytesIO(payload), "sample.mp4", root)
            self.assertEqual(result["mime_type"], "video/mp4")
            self.assertTrue(Path(result["path"]).is_file())
            self.assertEqual(resolve_media_path(root, result["stored_name"]), Path(result["path"]))

    def test_rejects_mismatched_file_signature(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                save_upload(io.BytesIO(b"not an mp4"), "sample.mp4", root)

    def test_rejects_oversized_upload(self):
        payload = bytes.fromhex("000000186674797069736f6d") + b"123456"
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                save_upload(io.BytesIO(payload), "sample.mp4", root, max_bytes=8)

    def test_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                resolve_media_path(root, "../outside.mp4")


if __name__ == "__main__":
    unittest.main()
