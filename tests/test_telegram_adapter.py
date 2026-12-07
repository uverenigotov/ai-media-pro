from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from publishing.telegram import (
    TelegramAdapterError,
    is_telegram_configured,
    publish_job,
)


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.payload


class TelegramAdapterTests(unittest.TestCase):
    def setUp(self):
        self.env = {
            key: os.environ.get(key)
            for key in ("PUBLISHING_TELEGRAM_BOT_TOKEN", "PUBLISHING_TELEGRAM_CHAT_ID")
        }
        os.environ.pop("PUBLISHING_TELEGRAM_BOT_TOKEN", None)
        os.environ.pop("PUBLISHING_TELEGRAM_CHAT_ID", None)

    def tearDown(self):
        for key, value in self.env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_requires_dedicated_publishing_credentials(self):
        self.assertFalse(is_telegram_configured())
        with self.assertRaisesRegex(TelegramAdapterError, "отдельные"):
            publish_job({"title": "Test"})

    def test_send_message_uses_explicit_credentials_and_returns_message_id(self):
        captured = {}

        def fake_open(request, timeout):
            captured["url"] = request.full_url
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["timeout"] = timeout
            return FakeResponse({
                "ok": True,
                "result": {"message_id": 321, "chat": {"id": -100123}},
            })

        result = publish_job(
            {"title": "Заголовок", "caption": "Текст публикации"},
            token="publishing-test-token",
            chat_id="-100123",
            opener=fake_open,
        )
        self.assertTrue(captured["url"].endswith("/sendMessage"))
        self.assertEqual(captured["body"]["chat_id"], "-100123")
        self.assertEqual(captured["body"]["text"], "Заголовок" + chr(10) * 2 + "Текст публикации")
        self.assertEqual(result["message_id"], 321)
        self.assertEqual(result["chat_id"], -100123)

    def test_send_photo_uses_multipart_and_does_not_change_source_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "cover.png"
            image_bytes = bytes.fromhex("89504e470d0a1a0a") + b"image-data"
            path.write_bytes(image_bytes)
            captured = {}

            def fake_open(request, timeout):
                captured["url"] = request.full_url
                captured["content_type"] = request.get_header("Content-type")
                captured["body"] = request.data
                return FakeResponse({
                    "ok": True,
                    "result": {"message_id": 654, "chat": {"id": -100123}},
                })

            result = publish_job(
                {"title": "Пост", "caption": "Описание"},
                path,
                token="publishing-test-token",
                chat_id="-100123",
                opener=fake_open,
            )
            self.assertTrue(captured["url"].endswith("/sendPhoto"))
            self.assertIn("multipart/form-data", captured["content_type"])
            self.assertIn(b"cover.png", captured["body"])
            self.assertIn(image_bytes, captured["body"])
            self.assertEqual(path.read_bytes(), image_bytes)
            self.assertEqual(result["message_id"], 654)

    def test_forbidden_destination_returns_safe_error(self):
        def fake_open(request, timeout):
            return FakeResponse({"ok": False, "error_code": 403, "description": "private details"})

        with self.assertRaisesRegex(TelegramAdapterError, "нет доступа") as caught:
            publish_job(
                {"title": "Test"},
                token="publishing-test-token",
                chat_id="-100123",
                opener=fake_open,
            )
        self.assertNotIn("private details", str(caught.exception))
        self.assertNotIn("publishing-test-token", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
