from __future__ import annotations

import json
import os
import io
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch

from publishing.telegram import (
    TelegramAdapterError,
    is_telegram_configured,
    publish_job,
    verify_telegram_connection,
    fit_telegram_caption,
    _telegram_length,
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
        self.assertEqual(
            captured["body"]["text"],
            "Заголовок" + chr(10) * 2 + "Текст публикации" + chr(10) * 2
            + "#smm #контент #продвижение #армавиртелеремонт #ремонтlcdtv #ремонтledtv #вейбкодинг #parfiloff #уверениготов",
        )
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


    def test_long_media_caption_is_automatically_shortened_and_keeps_phone_and_brand_tags(self):
        original = ("Подробное описание ремонта телевизоров и наших услуг. " * 40
                    + "\nТелефон: +7 929 850-19-93")
        shortened = fit_telegram_caption(original, limit=1024)
        self.assertLessEqual(_telegram_length(shortened), 1024)
        self.assertIn("+7 929 850-19-93", shortened)
        for tag in (
            "#smm", "#контент", "#продвижение", "#армавиртелеремонт",
            "#ремонтlcdtv", "#ремонтledtv", "#вейбкодинг", "#parfiloff", "#уверениготов",
        ):
            self.assertIn(tag, shortened)
        self.assertTrue(shortened.startswith("Подробное описание"))
        self.assertIn("…", shortened)

    def test_long_text_only_message_is_automatically_shortened_to_1024(self):
        original = ("Подробное описание ремонта телевизоров и наших услуг. " * 40
                    + "\\nТелефон: +7 929 850-19-93")
        captured = {}

        def fake_open(request, timeout):
            captured["body"] = json.loads(request.data.decode("utf-8"))
            return FakeResponse({
                "ok": True,
                "result": {"message_id": 322, "chat": {"id": -100123}},
            })

        result = publish_job(
            {"title": "Заголовок публикации", "caption": original},
            token="publishing-test-token",
            chat_id="-100123",
            opener=fake_open,
        )
        message = captured["body"]["text"]
        self.assertLessEqual(_telegram_length(message), 1024)
        self.assertIn("+7 929 850-19-93", message)
        self.assertIn("#армавиртелеремонт", message)
        self.assertIn("#уверениготов", message)
        self.assertIn("…", message)
        self.assertEqual(result["message_id"], 322)

    def test_mp4_is_sent_as_video(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "short-video.mp4"
            video_bytes = b"\x00\x00\x00\x18ftypisom" + b"video-payload"
            path.write_bytes(video_bytes)
            captured = {}

            def fake_open(request, timeout):
                captured["url"] = request.full_url
                captured["body"] = request.data
                return FakeResponse({
                    "ok": True,
                    "result": {"message_id": 656, "chat": {"id": -100123}},
                })

            result = publish_job(
                {"title": "Видео AI MEDIA PRO"},
                path,
                token="publishing-test-token",
                chat_id="-100123",
                opener=fake_open,
            )
            self.assertTrue(captured["url"].endswith("/sendVideo"))
            self.assertIn(video_bytes, captured["body"])
            self.assertEqual(result["message_id"], 656)

    def test_mov_is_sent_as_document_without_changing_source(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "camera.mov"
            mov_bytes = b"\x00\x00\x00\x18ftypqt  " + b"mov-payload"
            path.write_bytes(mov_bytes)
            captured = {}

            def fake_open(request, timeout):
                captured["url"] = request.full_url
                captured["body"] = request.data
                return FakeResponse({
                    "ok": True,
                    "result": {"message_id": 659, "chat": {"id": -100123}},
                })

            result = publish_job(
                {"title": "Видео MOV"},
                path,
                token="publishing-test-token",
                chat_id="-100123",
                opener=fake_open,
            )
            self.assertTrue(captured["url"].endswith("/sendDocument"))
            self.assertIn(mov_bytes, captured["body"])
            self.assertEqual(path.read_bytes(), mov_bytes)
            self.assertEqual(result["message_id"], 659)

    def test_avi_is_sent_as_document_without_changing_source(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "camera.avi"
            avi_bytes = b"RIFF" + b"\x10\x00\x00\x00" + b"AVI " + b"avi-payload"
            path.write_bytes(avi_bytes)
            captured = {}

            def fake_open(request, timeout):
                captured["url"] = request.full_url
                captured["body"] = request.data
                captured["content_type"] = request.get_header("Content-type")
                return FakeResponse({
                    "ok": True,
                    "result": {"message_id": 658, "chat": {"id": -100123}},
                })

            result = publish_job(
                {"title": "Видео AVI"},
                path,
                token="publishing-test-token",
                chat_id="-100123",
                opener=fake_open,
            )
            self.assertTrue(captured["url"].endswith("/sendDocument"))
            self.assertIn("video/x-msvideo", captured["body"].decode("utf-8", errors="ignore"))
            self.assertIn(avi_bytes, captured["body"])
            self.assertEqual(path.read_bytes(), avi_bytes)
            self.assertEqual(result["message_id"], 658)

    def test_gif_is_sent_as_animation(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "gemini-animation.gif"
            gif_bytes = b"GIF89a" + b"gif-payload"
            path.write_bytes(gif_bytes)
            captured = {}

            def fake_open(request, timeout):
                captured["url"] = request.full_url
                captured["body"] = request.data
                return FakeResponse({
                    "ok": True,
                    "result": {"message_id": 657, "chat": {"id": -100123}},
                })

            result = publish_job(
                {"title": "Анимация Gemini"},
                path,
                token="publishing-test-token",
                chat_id="-100123",
                opener=fake_open,
            )
            self.assertTrue(captured["url"].endswith("/sendAnimation"))
            self.assertIn(b'name="animation"', captured["body"])
            self.assertIn(gif_bytes, captured["body"])
            self.assertEqual(result["message_id"], 657)

    def test_webp_is_sent_as_document_not_photo(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "cover.webp"
            path.write_bytes(b"RIFF" + b"0000" + b"WEBP" + b"image-data")
            captured = {}

            def fake_open(request, timeout):
                captured["url"] = request.full_url
                return FakeResponse({
                    "ok": True,
                    "result": {"message_id": 655, "chat": {"id": -100123}},
                })

            publish_job(
                {"title": "Пост"},
                path,
                token="publishing-test-token",
                chat_id="-100123",
                opener=fake_open,
            )
            self.assertTrue(captured["url"].endswith("/sendDocument"))

    def test_read_only_connection_check_verifies_channel_post_permission(self):
        payloads = iter([
            {"ok": True, "result": {"id": 55, "username": "publishing_bot"}},
            {"ok": True, "result": {"id": -100123, "type": "channel", "title": "AI MEDIA PRO"}},
            {"ok": True, "result": {"status": "administrator", "can_post_messages": True}},
        ])
        methods = []

        def fake_open(request, timeout):
            methods.append(request.full_url.rsplit("/", 1)[-1].split("?", 1)[0])
            return FakeResponse(next(payloads))

        result = verify_telegram_connection(
            token="publishing-test-token",
            chat_id="@ai_media_pro",
            opener=fake_open,
        )
        self.assertEqual(methods, ["getMe", "getChat", "getChatMember"])
        self.assertEqual(result["bot_username"], "publishing_bot")
        self.assertTrue(result["can_publish"])

    def test_read_only_connection_check_rejects_channel_without_post_right(self):
        payloads = iter([
            {"ok": True, "result": {"id": 55, "username": "publishing_bot"}},
            {"ok": True, "result": {"id": -100123, "type": "channel", "title": "AI MEDIA PRO"}},
            {"ok": True, "result": {"status": "administrator", "can_post_messages": False}},
        ])

        def fake_open(request, timeout):
            return FakeResponse(next(payloads))

        with self.assertRaisesRegex(TelegramAdapterError, "права публикации"):
            verify_telegram_connection(
                token="publishing-test-token",
                chat_id="@ai_media_pro",
                opener=fake_open,
            )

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


    def test_http_401_during_connection_check_is_reported_as_token_error(self):
        def fake_open(request, timeout):
            raise HTTPError(
                request.full_url, 401, "Unauthorized", {},
                io.BytesIO(json.dumps({
                    "ok": False, "error_code": 401, "description": "Unauthorized"
                }).encode("utf-8")),
            )

        with self.assertRaisesRegex(TelegramAdapterError, "отклонил токен") as caught:
            verify_telegram_connection(
                token="publishing-test-token",
                chat_id="-100123",
                opener=fake_open,
            )
        self.assertNotIn("publishing-test-token", str(caught.exception))

    def test_http_403_during_publish_is_reported_as_access_error(self):
        def fake_open(request, timeout):
            raise HTTPError(
                request.full_url, 403, "Forbidden", {},
                io.BytesIO(json.dumps({
                    "ok": False, "error_code": 403, "description": "Forbidden"
                }).encode("utf-8")),
            )

        with self.assertRaisesRegex(TelegramAdapterError, "нет доступа"):
            publish_job(
                {"title": "Test"},
                token="publishing-test-token",
                chat_id="-100123",
                opener=fake_open,
            )

    def test_group_member_is_allowed_without_can_send_messages_field(self):
        payloads = iter([
            {"ok": True, "result": {"id": 55, "username": "publishing_bot"}},
            {"ok": True, "result": {"id": -100123, "type": "supergroup", "title": "AI MEDIA PRO"}},
            {"ok": True, "result": {"status": "member", "user": {"id": 55}}},
        ])

        def fake_open(request, timeout):
            return FakeResponse(next(payloads))

        result = verify_telegram_connection(
            token="publishing-test-token",
            chat_id="-100123",
            opener=fake_open,
        )
        self.assertTrue(result["can_publish"])
        self.assertEqual(result["chat_type"], "supergroup")

    def test_restricted_group_member_requires_explicit_send_permission(self):
        payloads = iter([
            {"ok": True, "result": {"id": 55, "username": "publishing_bot"}},
            {"ok": True, "result": {"id": -100123, "type": "group", "title": "AI MEDIA PRO"}},
            {"ok": True, "result": {
                "status": "restricted", "is_member": True, "can_send_messages": False
            }},
        ])

        def fake_open(request, timeout):
            return FakeResponse(next(payloads))

        with self.assertRaisesRegex(TelegramAdapterError, "права публикации"):
            verify_telegram_connection(
                token="publishing-test-token",
                chat_id="-100123",
                opener=fake_open,
            )


    def test_channel_creator_is_allowed_to_publish(self):
        payloads = iter([
            {"ok": True, "result": {"id": 55, "username": "publishing_bot"}},
            {"ok": True, "result": {"id": -100123, "type": "channel", "title": "AI MEDIA PRO"}},
            {"ok": True, "result": {"status": "creator", "user": {"id": 55}}},
        ])

        def fake_open(request, timeout):
            return FakeResponse(next(payloads))

        result = verify_telegram_connection(
            token="publishing-test-token",
            chat_id="-100123",
            opener=fake_open,
        )
        self.assertTrue(result["can_publish"])


if __name__ == "__main__":
    unittest.main()
