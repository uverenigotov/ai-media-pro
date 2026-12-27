"""Offline tests for Instagram-only Metricool scheduling."""
import json
import unittest

from publishing.metricool_instagram import (
    build_instagram_schedule_arguments,
    find_instagram_brand,
    validate_instagram_brand_timezone,
    validate_instagram_media,
    validate_instagram_media_set,
)
from publishing.metricool_mcp import MCPTool, MetricoolMCPError


class MetricoolInstagramTests(unittest.TestCase):
    def setUp(self):
        self.brand = {
            "id": 8575783,
            "label": "Армавиртелеремонт",
            "timezone": "Europe/Moscow",
            "networksData": {"instagramData": {"id": "instagram-account"}},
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

    def test_selects_instagram_brand(self):
        other = {"id": 1, "label": "Other", "networksData": {"facebookData": {"id": "fb"}}}
        self.assertEqual(find_instagram_brand([other, self.brand])["id"], 8575783)

    def test_rejects_missing_or_ambiguous_instagram_brand(self):
        with self.assertRaisesRegex(MetricoolMCPError, "не найден"):
            find_instagram_brand([{"id": 1, "networksData": {"facebookData": "x"}}])
        with self.assertRaisesRegex(MetricoolMCPError, "несколько брендов"):
            find_instagram_brand([
                self.brand,
                {"id": 2, "label": "Second", "networksData": {"instagramData": "x"}},
            ], preferred_name="Missing")

    def test_requires_matching_brand_timezone(self):
        self.assertEqual(validate_instagram_brand_timezone(self.brand, "Europe/Moscow"), "Europe/Moscow")
        with self.assertRaisesRegex(MetricoolMCPError, "не совпадает"):
            validate_instagram_brand_timezone(self.brand, "Europe/Berlin")

    def test_builds_instagram_only_image_post_and_local_time(self):
        args = build_instagram_schedule_arguments(
            self.tool, self.brand,
            scheduled_at_utc="2026-12-13T00:35:00+00:00",
            timezone_name="Europe/Moscow",
            text="Пост для Instagram",
            media_url="https://downloader.disk.yandex.ru/disk/signed-image",
            media_kind="image",
        )
        info = json.loads(args["info"])
        self.assertEqual(args["blogId"], 8575783)
        self.assertEqual(args["date"], "2026-12-13T03:35:00+03:00")
        self.assertEqual(info["providers"], [{
            "network": "instagram",
            "instagramData": {"type": "POST", "showReelOnFeed": True},
        }])
        self.assertEqual(info["media"], ["https://downloader.disk.yandex.ru/disk/signed-image"])
        self.assertEqual(info["publicationDate"], {
            "dateTime": "2026-12-13T03:35:00",
            "timezone": "Europe/Moscow",
        })

    def test_builds_instagram_carousel_with_ordered_media_urls(self):
        urls = [
            "https://media.example.com/first.jpg",
            "https://media.example.com/second.jpg",
            "https://media.example.com/third.jpg",
        ]
        args = build_instagram_schedule_arguments(
            self.tool, self.brand,
            scheduled_at_utc="2026-12-13T00:35:00+00:00",
            timezone_name="Europe/Moscow",
            text="Карусель для Instagram",
            media_url=urls,
            media_kind="image",
        )
        info = json.loads(args["info"])
        self.assertEqual(info["media"], urls)
        self.assertEqual(info["providers"][0]["instagramData"]["type"], "POST")

    def test_instagram_media_set_accepts_multiple_images_and_rejects_video_carousel(self):
        from io import BytesIO
        from PIL import Image

        images = []
        for color in ((10, 20, 30), (40, 50, 60), (70, 80, 90)):
            stream = BytesIO()
            Image.new("RGB", (320, 320), color).save(stream, format="JPEG")
            images.append((stream.getvalue(), "image/jpeg"))
        self.assertEqual(validate_instagram_media_set(images), "image")
        with self.assertRaisesRegex(ValueError, "несколько изображений"):
            validate_instagram_media_set(images[:2] + [(bytes.fromhex("0000001866747970"), "video/mp4")])

    def test_instagram_carousel_rejects_more_than_ten_urls(self):
        urls = [f"https://media.example.com/{index}.jpg" for index in range(11)]
        with self.assertRaisesRegex(ValueError, "не более 10"):
            build_instagram_schedule_arguments(
                self.tool, self.brand,
                scheduled_at_utc="2026-12-13T00:35:00+00:00",
                timezone_name="Europe/Moscow",
                text="Тест",
                media_url=urls,
                media_kind="image",
            )

    def test_video_is_scheduled_as_reel_not_facebook_post(self):
        args = build_instagram_schedule_arguments(
            self.tool, self.brand,
            scheduled_at_utc="2026-12-13T00:35:00+00:00",
            timezone_name="Europe/Moscow",
            text="Видео для Instagram",
            media_url="https://downloader.disk.yandex.ru/disk/signed-video",
            media_kind="video",
        )
        info = json.loads(args["info"])
        self.assertEqual(info["providers"], [{
            "network": "instagram",
            "instagramData": {"type": "REEL", "showReelOnFeed": True},
        }])
        self.assertEqual([p["network"] for p in info["providers"]], ["instagram"])

    def test_refuses_unsupported_instagram_media_kind(self):
        with self.assertRaisesRegex(ValueError, "неизвестный тип медиа"):
            build_instagram_schedule_arguments(
                self.tool, self.brand,
                scheduled_at_utc="2026-12-13T00:35:00+00:00",
                timezone_name="Europe/Moscow",
                text="Тест",
                media_url="https://example.com/image.jpg",
                media_kind="gif",
            )

    def test_refuses_non_https_media(self):
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            build_instagram_schedule_arguments(
                self.tool, self.brand,
                scheduled_at_utc="2026-12-13T00:35:00+00:00",
                timezone_name="Europe/Moscow",
                text="Тест",
                media_url="http://example.com/image.jpg",
                media_kind="image",
            )

    def test_refuses_schema_without_info(self):
        tool = MCPTool(
            name="createScheduledPost",
            description="Schedule",
            input_schema={
                "required": ["blogId", "date", "network"],
                "properties": {
                    "blogId": {"type": "integer"},
                    "date": {"type": "string"},
                    "network": {"type": "string"},
                },
            },
        )
        with self.assertRaises(MetricoolMCPError):
            build_instagram_schedule_arguments(
                tool, self.brand,
                scheduled_at_utc="2026-12-13T00:35:00+00:00",
                timezone_name="Europe/Moscow",
                text="Тест",
                media_url="https://example.com/image.jpg",
                media_kind="image",
            )

    def test_validates_real_png_image(self):
        from io import BytesIO
        from PIL import Image

        stream = BytesIO()
        Image.new("RGB", (320, 320), (20, 40, 60)).save(stream, format="PNG")
        self.assertEqual(validate_instagram_media(stream.getvalue(), "image/png"), "image")

    def test_validates_instagram_media_mime(self):
        with self.assertRaisesRegex(ValueError, "поддерживаются"):
            validate_instagram_media(b"image bytes", "image/gif")


if __name__ == "__main__":
    unittest.main()
