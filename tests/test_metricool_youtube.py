"""Offline tests for Metricool YouTube video and Shorts scheduling."""
import json
import unittest

from publishing.metricool_mcp import MCPTool, MetricoolMCPError
from publishing.metricool_youtube import (
    build_youtube_schedule_arguments,
    find_youtube_brand,
    validate_youtube_brand_timezone,
    validate_youtube_video,
    youtube_request_fingerprint,
)


class MetricoolYouTubeTests(unittest.TestCase):
    def setUp(self):
        self.brand = {
            "id": 8575783,
            "label": "Армавиртелеремонт",
            "timezone": "Europe/Moscow",
            "networksData": {"youtubeData": "UCpvooIUO2ZhHp4C9ZHJCxTw"},
        }
        self.tool = MCPTool(
            name="createScheduledPost",
            description="Schedule a post",
            input_schema={
                "type": "object",
                "required": ["blogId", "date", "info"],
                "properties": {
                    "blogId": {"type": "integer"},
                    "date": {"type": "string"},
                    "info": {"type": "string"},
                },
            },
        )

    def test_selects_youtube_brand_and_timezone(self):
        self.assertEqual(find_youtube_brand([self.brand])["id"], 8575783)
        with self.assertRaisesRegex(MetricoolMCPError, "не найден"):
            find_youtube_brand([{"id": 1, "networksData": {"tiktokData": "x"}}])
        self.assertEqual(
            validate_youtube_brand_timezone(self.brand, "Europe/Moscow"),
            "Europe/Moscow",
        )
        with self.assertRaisesRegex(MetricoolMCPError, "не совпадает"):
            validate_youtube_brand_timezone(self.brand, "Europe/Berlin")

    def test_video_container_validation(self):
        validate_youtube_video(b"\x00\x00\x00\x18ftypisom", "video/mp4", 1024)
        validate_youtube_video(b"ftypqt  ", "video/quicktime", 1024)
        with self.assertRaisesRegex(ValueError, "MP4 или MOV"):
            validate_youtube_video(b"ftyp", "video/x-msvideo", 1024)
        with self.assertRaisesRegex(ValueError, "контейнера"):
            validate_youtube_video(b"not a video", "video/mp4", 1024)

    def test_builds_unlisted_video_and_shorts_payloads(self):
        common = dict(
            tool=self.tool,
            brand=self.brand,
            scheduled_at_utc="2026-12-13T00:35:00+00:00",
            timezone_name="Europe/Moscow",
            title="Проверка телевизора LG",
            text="Описание ролика",
            media_url="https://example.com/video.mp4",
            privacy="unlisted",
            made_for_kids=False,
            is_ai_generated_content=True,
        )
        video = build_youtube_schedule_arguments(**common, video_type="video")
        info = json.loads(video["info"])
        self.assertEqual(info["providers"][0]["network"], "youtube")
        self.assertEqual(info["providers"], [{"network": "youtube"}])
        data = info["youtubeData"]
        self.assertEqual(data["title"], "Проверка телевизора LG")
        self.assertEqual(data["type"], "video")
        self.assertEqual(data["privacy"], "unlisted")
        self.assertFalse(data["madeForKids"])
        self.assertTrue(data["isAiGeneratedContent"])
        self.assertEqual(info["publicationDate"]["dateTime"], "2026-12-13T03:35:00")
        short = build_youtube_schedule_arguments(**common, video_type="short")
        short_info = json.loads(short["info"])
        self.assertEqual(short_info["providers"], [{"network": "youtube"}])
        self.assertEqual(short_info["youtubeData"]["type"], "short")
        self.assertFalse(short_info["youtubeData"]["madeForKids"])

    def test_rejects_missing_title_audience_and_non_https(self):
        common = dict(
            tool=self.tool, brand=self.brand,
            scheduled_at_utc="2026-12-13T00:35:00+00:00",
            timezone_name="Europe/Moscow", text="Описание",
            media_url="https://example.com/video.mp4", video_type="video",
            privacy="unlisted", made_for_kids=False,
        )
        with self.assertRaisesRegex(ValueError, "заголовок"):
            build_youtube_schedule_arguments(**{**common, "title": ""})
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            build_youtube_schedule_arguments(**{**common, "title": "Title", "media_url": "http://example.com/v.mp4"})
        with self.assertRaisesRegex(ValueError, "Укажите"):
            build_youtube_schedule_arguments(**{**common, "title": "Title", "made_for_kids": None})

    def test_fingerprint_changes_with_privacy_and_audience(self):
        base = youtube_request_fingerprint(
            "job", "8575783", "2026-12-13T00:35:00+00:00", "Title", "Desc",
            "abc", "video", "unlisted", False, False,
        )
        self.assertEqual(base, youtube_request_fingerprint(
            "job", "8575783", "2026-12-13T00:35:00+00:00", "Title", "Desc",
            "abc", "video", "unlisted", False, False,
        ))
        self.assertNotEqual(base, youtube_request_fingerprint(
            "job", "8575783", "2026-12-13T00:35:00+00:00", "Title", "Desc",
            "abc", "video", "public", False, False,
        ))


if __name__ == "__main__":
    unittest.main()
