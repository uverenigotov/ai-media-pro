"""Offline tests for TikTok Metricool video and carousel scheduling."""
import json
import unittest
from io import BytesIO

from PIL import Image

from publishing.metricool_mcp import MCPTool, MetricoolMCPError
from publishing.metricool_tiktok import (
    build_tiktok_schedule_arguments,
    find_tiktok_brand,
    validate_tiktok_brand_timezone,
    validate_tiktok_media,
    validate_tiktok_media_set,
)


class MetricoolTikTokTests(unittest.TestCase):
    def setUp(self):
        self.brand = {
            "id": 8575783,
            "label": "Армавиртелеремонт",
            "timezone": "Europe/Moscow",
            "networksData": {"tiktokData": {"id": "tiktok-account"}},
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

    @staticmethod
    def image_bytes(fmt="JPEG", size=(640, 640)):
        stream = BytesIO()
        Image.new("RGB", size, (20, 40, 60)).save(stream, format=fmt)
        return stream.getvalue()

    def test_selects_tiktok_brand_and_requires_timezone(self):
        self.assertEqual(find_tiktok_brand([self.brand])["id"], 8575783)
        with self.assertRaisesRegex(MetricoolMCPError, "не найден"):
            find_tiktok_brand([{"id": 2, "networksData": {"instagramData": "x"}}])
        self.assertEqual(validate_tiktok_brand_timezone(self.brand, "Europe/Moscow"), "Europe/Moscow")
        with self.assertRaisesRegex(MetricoolMCPError, "не совпадает"):
            validate_tiktok_brand_timezone(self.brand, "Europe/Berlin")

    def test_validates_jpeg_and_webp_but_rejects_png(self):
        self.assertEqual(validate_tiktok_media(self.image_bytes("JPEG"), "image/jpeg"), "image")
        self.assertEqual(validate_tiktok_media(self.image_bytes("WEBP"), "image/webp"), "image")
        with self.assertRaisesRegex(ValueError, "PNG не поддерживается"):
            validate_tiktok_media(self.image_bytes("PNG"), "image/png")

    def test_rejects_images_above_1080_and_over_20mb(self):
        with self.assertRaisesRegex(ValueError, "1080"):
            validate_tiktok_media(self.image_bytes("JPEG", (1200, 1200)), "image/jpeg")
        with self.assertRaisesRegex(ValueError, "20 МБ"):
            validate_tiktok_media(b"x" * (20 * 1024 * 1024 + 1), "image/jpeg")

    def test_rejects_mixed_media_and_too_many_photos(self):
        image = (self.image_bytes(), "image/jpeg")
        video = (b"\x00\x00\x00\x18ftypisom", "video/mp4")
        with self.assertRaisesRegex(ValueError, "смешивать"):
            validate_tiktok_media_set([image, video])
        with self.assertRaisesRegex(ValueError, "не более 35"):
            validate_tiktok_media_set([image] * 36)

    def test_builds_video_schedule_and_carousel_schedule(self):
        common = dict(
            tool=self.tool, brand=self.brand,
            scheduled_at_utc="2026-12-13T00:35:00+00:00",
            timezone_name="Europe/Moscow", text="Тест TikTok",
            title="Заголовок TikTok",
        )
        video = build_tiktok_schedule_arguments(
            **common, media_urls=["https://example.com/video.mp4"], media_kind="video"
        )
        info = json.loads(video["info"])
        self.assertEqual(info["providers"], [{"network": "tiktok"}])
        self.assertEqual(info["tiktokData"]["title"], "Заголовок TikTok")
        self.assertNotIn("tiktokData", info["providers"][0])
        self.assertEqual(info["text"], "Тест TikTok")
        self.assertTrue(info["autoPublish"])
        self.assertEqual(info["media"], ["https://example.com/video.mp4"])
        self.assertEqual(info["publicationDate"]["dateTime"], "2026-12-13T03:35:00")
        carousel = build_tiktok_schedule_arguments(
            **common,
            media_urls=["https://example.com/1.jpg", "https://example.com/2.webp"],
            media_kind="image",
            auto_publish=False,
        )
        carousel_info = json.loads(carousel["info"])
        self.assertEqual(len(carousel_info["media"]), 2)
        self.assertFalse(carousel_info["autoPublish"])

    def test_rejects_non_https_and_video_multiple_files(self):
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            build_tiktok_schedule_arguments(
                self.tool, self.brand,
                scheduled_at_utc="2026-12-13T00:35:00+00:00",
                timezone_name="Europe/Moscow", text="Test",
                media_urls=["http://example.com/a.jpg"], media_kind="image",
            )
        with self.assertRaisesRegex(ValueError, "одно видео"):
            build_tiktok_schedule_arguments(
                self.tool, self.brand,
                scheduled_at_utc="2026-12-13T00:35:00+00:00",
                timezone_name="Europe/Moscow", text="Test",
                media_urls=["https://example.com/a.mp4", "https://example.com/b.mp4"],
                media_kind="video",
            )


if __name__ == "__main__":
    unittest.main()
