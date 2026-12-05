import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from publishing.store import connect, initialize, register_media
from publishing.telegram import TelegramPublishError, publish_telegram


class FakeResponse:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.value).encode("utf-8")


class TelegramAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = self.root / "publishing.sqlite3"
        initialize(self.db)

    def tearDown(self):
        self.temp.cleanup()

    def test_sends_text_using_bot_api_and_returns_message_id(self):
        job = {"platform": "telegram", "title": "Test", "caption": "Hello"}
        captured = {}

        def opener(request, timeout):
            captured["url"] = request.full_url
            captured["body"] = request.data
            return FakeResponse({"ok": True, "result": {"message_id": 321}})

        result = publish_telegram(
            job, media_root=self.root, token="test-token", chat_id="@test_channel",
            opener=opener,
        )
        self.assertEqual(result["remote_post_id"], "321")
        self.assertIn("sendMessage", captured["url"])
        self.assertIn(b'"chat_id": "@test_channel"', captured["body"])
        self.assertNotIn("test-token", str(result))

    def test_rejects_missing_credentials_without_network_call(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(TelegramPublishError):
                publish_telegram(
                    {"platform": "telegram", "caption": "Hello"},
                    media_root=self.root, opener=lambda *a, **k: self.fail("network call"),
                )

    def test_rejects_other_platform(self):
        with self.assertRaises(TelegramPublishError):
            publish_telegram(
                {"platform": "vk", "caption": "Hello"},
                media_root=self.root, token="x", chat_id="y",
                opener=lambda *a, **k: self.fail("network call"),
            )

    def test_telegram_api_rejection_is_sanitized(self):
        def opener(request, timeout):
            return FakeResponse({"ok": False, "description": "chat not found"})
        with self.assertRaisesRegex(TelegramPublishError, "chat not found"):
            publish_telegram(
                {"platform": "telegram", "caption": "Hello"},
                media_root=self.root, token="secret", chat_id="bad-chat", opener=opener,
            )

    def test_uploads_photo_from_private_media_storage(self):
        image_bytes = b"\x89PNG\r\n\x1a\n" + b"fake-png-data"
        media_path = self.root / "photo.png"
        media_path.write_bytes(image_bytes)
        import hashlib
        media = {
            "media_key": "media-1", "original_name": "photo.png",
            "stored_name": "photo.png", "mime_type": "image/png",
            "size_bytes": len(image_bytes), "sha256": hashlib.sha256(image_bytes).hexdigest(),
        }
        register_media(self.db, media)
        captured = {}

        def opener(request, timeout):
            captured["url"] = request.full_url
            captured["body"] = request.data
            return FakeResponse({"ok": True, "result": {"message_id": 456}})

        job = {"platform": "telegram", "caption": "Photo", "media_key": "media-1"}
        with patch.dict("os.environ", {"PUBLISHING_DB_PATH": str(self.db)}):
            result = publish_telegram(
                job, media_root=self.root, token="test-token", chat_id="@test_channel",
                opener=opener,
            )
        self.assertEqual(result["remote_post_id"], "456")
        self.assertIn(b"sendPhoto", captured["url"].encode())
        self.assertIn(image_bytes, captured["body"])


if __name__ == "__main__":
    unittest.main()
