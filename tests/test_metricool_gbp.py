"""Offline tests for schema-validated Metricool Google Business scheduling."""
import random
import unittest
from io import BytesIO

from PIL import Image

from publishing.metricool_gbp import (
    build_gbp_schedule_arguments,
    find_gbp_brand,
    find_scheduling_tool,
    parse_schedule_result,
    request_fingerprint,
    validate_gbp_image_bytes,
    validate_gbp_video_bytes,
    validate_gbp_text,
    validate_gbp_brand_timezone,
    resolve_gbp_content_mode,
)
from publishing.metricool_mcp import MCPTool, MetricoolMCPError


class MetricoolGbpTests(unittest.TestCase):
    def setUp(self):
        self.brand = {
            "id": 12345,
            "label": "Армавиртелеремонт",
            "networksData": {"gbpData": "accounts/1/locations/2"},
        }
        self.tool = MCPTool(
            name="create_scheduled_post",
            description="Create a scheduled post",
            input_schema={
                "type": "object",
                "required": ["blog_id", "date", "timezone", "networks", "text"],
                "properties": {
                    "blog_id": {"type": "integer"},
                    "date": {"type": "string"},
                    "timezone": {"type": "string"},
                    "networks": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": ["facebook", "google_business", "instagram"],
                        },
                    },
                    "text": {"type": "string"},
                    "media": {"type": "array", "items": {"type": "string"}},
                },
            },
        )

    def test_gbp_text_limit_accepts_1500_utf16_units(self):
        self.assertEqual(validate_gbp_text("a" * 1500), 1500)
        self.assertEqual(validate_gbp_text("a" * 1498 + "😀"), 1500)

    def test_gbp_text_limit_rejects_more_than_1500_utf16_units(self):
        with self.assertRaisesRegex(ValueError, "1500"):
            validate_gbp_text("a" * 1499 + "😀")

    def test_requires_metricool_brand_timezone_match(self):
        brand = {**self.brand, "timezone": "Europe/Moscow"}
        self.assertEqual(validate_gbp_brand_timezone(brand, "Europe/Moscow"), "Europe/Moscow")
        with self.assertRaisesRegex(MetricoolMCPError, "не совпадает"):
            validate_gbp_brand_timezone(brand, "Europe/Berlin")

    def test_refuses_to_schedule_when_metricool_brand_timezone_is_missing(self):
        with self.assertRaisesRegex(MetricoolMCPError, "часовой пояс бренда"):
            validate_gbp_brand_timezone(self.brand, "Europe/Moscow")

    def test_selects_existing_gbp_brand(self):
        brand = find_gbp_brand([{"id": 1, "label": "Other", "networksData": {"instagramData": "x"}}, self.brand])
        self.assertEqual(brand["label"], "Армавиртелеремонт")

    def test_builds_only_schema_supported_arguments(self):
        args = build_gbp_schedule_arguments(
            self.tool,
            self.brand,
            scheduled_at_utc="2026-12-13T00:35:00+00:00",
            timezone_name="Europe/Moscow",
            text="Проверочная публикация",
        )
        self.assertEqual(args["blog_id"], 12345)
        self.assertEqual(args["timezone"], "Europe/Moscow")
        self.assertEqual(args["networks"], ["google_business"])
        self.assertEqual(args["text"], "Проверочная публикация")
        self.assertEqual(args["date"], "2026-12-13T03:35:00+03:00")
        self.assertNotIn("media", args)



    def test_builds_gmb_provider_with_empty_optional_data_object(self):
        tool = MCPTool(
            name="create_scheduled_post",
            description="Create post",
            input_schema={
                "required": ["blog_id", "date", "timezone", "providers", "text"],
                "properties": {
                    "blog_id": {"type": "integer"},
                    "date": {"type": "string"},
                    "timezone": {"type": "string"},
                    "providers": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["provider", "gmbData"],
                            "properties": {
                                "provider": {"type": "string", "enum": ["facebook", "gmb"]},
                                "gmbData": {"type": "object", "properties": {}},
                            },
                        },
                    },
                    "text": {"type": "string"},
                },
            },
        )
        args = build_gbp_schedule_arguments(
            tool, self.brand,
            scheduled_at_utc="2026-12-13T00:35:00+00:00",
            timezone_name="Europe/Moscow",
            text="Тест",
        )
        self.assertEqual(args["providers"], [{"provider": "gmb", "gmbData": {}}])

    def test_uses_existing_gmb_registry_when_mcp_network_schema_is_open(self):
        tool = MCPTool(
            name="create_scheduled_post",
            description="Create post",
            input_schema={
                "required": ["blog_id", "date", "timezone", "networks", "text"],
                "properties": {
                    "blog_id": {"type": "integer"},
                    "date": {"type": "string"},
                    "timezone": {"type": "string"},
                    "networks": {"type": "array", "items": {"type": "string"}},
                    "text": {"type": "string"},
                },
            },
        )
        args = build_gbp_schedule_arguments(
            tool, self.brand,
            scheduled_at_utc="2026-12-13T00:35:00+00:00",
            timezone_name="Europe/Moscow",
            text="Тест",
        )
        self.assertEqual(args["networks"], ["gmb"])

    def test_refuses_to_guess_network_when_schema_does_not_allow_gbp(self):
        tool = MCPTool(
            name="create_scheduled_post",
            description="Create post",
            input_schema={
                "required": ["blog_id", "date", "timezone", "networks", "text"],
                "properties": {
                    "blog_id": {"type": "integer"},
                    "date": {"type": "string"},
                    "timezone": {"type": "string"},
                    "networks": {"type": "array", "items": {"type": "string", "enum": ["facebook"]}},
                    "text": {"type": "string"},
                },
            },
        )
        with self.assertRaises(MetricoolMCPError):
            build_gbp_schedule_arguments(
                tool, self.brand,
                scheduled_at_utc="2026-12-13T00:35:00+00:00",
                timezone_name="Europe/Moscow",
                text="Тест",
            )

    def _image_tool(self):
        return MCPTool(
            name="create_scheduled_post",
            description="Create a scheduled post with media",
            input_schema={
                "type": "object",
                "required": ["blog_id", "date", "timezone", "providers", "text"],
                "properties": {
                    "blog_id": {"type": "integer"},
                    "date": {"type": "string"},
                    "timezone": {"type": "string"},
                    "text": {"type": "string"},
                    "media": {"type": "array", "items": {"type": "string"}},
                    "providers": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["provider", "gmbData"],
                            "properties": {
                                "provider": {"type": "string", "enum": ["gmb", "facebook"]},
                                "gmbData": {
                                    "type": "object",
                                    "required": ["type"],
                                    "properties": {
                                        "type": {"type": "string", "enum": ["publication", "photo"]}
                                    },
                                },
                            },
                        },
                    },
                },
            },
        )

    def test_content_mode_can_select_text_without_sending_attached_image(self):
        choice = resolve_gbp_content_mode(
            text="Текст поста",
            has_media=True,
            media_kind="image",
            mode="text",
        )
        self.assertEqual(choice, {"send_media": False, "text": "Текст поста"})

    def test_content_mode_can_select_photo_gallery_without_sending_caption(self):
        choice = resolve_gbp_content_mode(
            text="Текст поста",
            has_media=True,
            media_kind="image",
            mode="photo",
        )
        self.assertEqual(choice, {"send_media": True, "text": ""})

    def test_video_remains_gallery_only_and_discards_caption_for_gbp(self):
        choice = resolve_gbp_content_mode(
            text="Описание видео",
            has_media=True,
            media_kind="video",
            mode="text",
        )
        self.assertEqual(choice, {"send_media": True, "text": ""})

    def test_content_mode_requires_explicit_choice_when_text_and_photo_exist(self):
        with self.assertRaisesRegex(ValueError, "Выберите текстовую публикацию"):
            resolve_gbp_content_mode(
                text="Текст поста",
                has_media=True,
                media_kind="image",
                mode="",
            )

    def test_rejects_text_plus_photo_for_google_business_metricool(self):
        url = "https://downloader.disk.yandex.ru/disk/signed-example"
        with self.assertRaisesRegex(ValueError, "отправляются раздельно"):
            build_gbp_schedule_arguments(
                self._image_tool(), self.brand,
                scheduled_at_utc="2026-12-13T00:35:00+00:00",
                timezone_name="Europe/Moscow",
                text="Пост с фотографией",
                media_urls=[url],
            )

    def test_photo_only_uses_photo_type_and_empty_text(self):
        url = "https://downloader.disk.yandex.ru/disk/signed-example"
        args = build_gbp_schedule_arguments(
            self._image_tool(), self.brand,
            scheduled_at_utc="2026-12-13T00:35:00+00:00",
            timezone_name="Europe/Moscow",
            text="",
            media_urls=[url],
        )
        self.assertEqual(args["text"], "")
        self.assertEqual(args["providers"], [{"provider": "gmb", "gmbData": {"type": "photo"}}])

    def test_refuses_to_drop_media_when_tool_schema_has_no_media_field(self):
        properties = dict(self.tool.input_schema["properties"])
        properties.pop("media", None)
        tool_without_media = MCPTool(
            name=self.tool.name,
            description=self.tool.description,
            input_schema={
                **self.tool.input_schema,
                "properties": properties,
            },
        )
        with self.assertRaises(MetricoolMCPError):
            build_gbp_schedule_arguments(
                tool_without_media, self.brand,
                scheduled_at_utc="2026-12-13T00:35:00+00:00",
                timezone_name="Europe/Moscow",
                text="",
                media_urls=["https://downloader.disk.yandex.ru/disk/signed-example"],
            )

    def test_rejects_non_https_media_urls(self):
        with self.assertRaises(ValueError):
            build_gbp_schedule_arguments(
                self._image_tool(), self.brand,
                scheduled_at_utc="2026-12-13T00:35:00+00:00",
                timezone_name="Europe/Moscow",
                text="Текст",
                media_urls=["http://example.com/image.jpg"],
            )

    def test_validates_google_business_jpeg_dimensions_and_size(self):
        pixels = random.Random(42).randbytes(256 * 256 * 3)
        image = Image.frombytes("RGB", (256, 256), pixels)
        stream = BytesIO()
        image.save(stream, format="JPEG", quality=95)
        result = validate_gbp_image_bytes(stream.getvalue(), "image/jpeg")
        self.assertEqual(result["width"], 256)
        self.assertEqual(result["height"], 256)
        self.assertGreaterEqual(result["size_bytes"], 10 * 1024)

    def test_rejects_small_or_unsupported_google_business_images(self):
        with self.assertRaisesRegex(ValueError, "JPG или PNG"):
            validate_gbp_image_bytes(b"x" * (20 * 1024), "image/webp")
        with self.assertRaisesRegex(ValueError, "10 КБ"):
            validate_gbp_image_bytes(b"x" * 100, "image/jpeg")

    def test_video_uses_photo_gallery_type_without_caption(self):
        url = "https://downloader.disk.yandex.ru/disk/signed-video"
        args = build_gbp_schedule_arguments(
            self._image_tool(), self.brand,
            scheduled_at_utc="2026-12-13T00:35:00+00:00",
            timezone_name="Europe/Moscow",
            text="",
            media_urls=[url],
            media_kind="video",
        )
        self.assertEqual(args["text"], "")
        self.assertEqual(args["providers"], [{"provider": "gmb", "gmbData": {"type": "photo"}}])

    def test_video_with_caption_is_adapted_to_gallery_without_caption(self):
        url = "https://downloader.disk.yandex.ru/disk/signed-video"
        args = build_gbp_schedule_arguments(
            self._image_tool(), self.brand,
            scheduled_at_utc="2026-12-13T00:35:00+00:00",
            timezone_name="Europe/Moscow",
            text="Короткое видео о ремонте #армавиртелеремонт",
            media_urls=[url],
            media_kind="video",
        )
        self.assertEqual(args["text"], "")
        self.assertEqual(args["media"], [url])
        self.assertEqual(args["providers"], [{"provider": "gmb", "gmbData": {"type": "photo"}}])

    def test_builds_current_metricool_mcp_info_payload(self):
        tool = MCPTool(
            name="createScheduledPost",
            description="Schedule a post using a JSON info payload",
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
        args = build_gbp_schedule_arguments(
            tool, self.brand,
            scheduled_at_utc="2026-12-13T00:35:00+00:00",
            timezone_name="Europe/Moscow",
            text="Текстовая публикация",
        )
        import json
        info = json.loads(args["info"])
        self.assertEqual(args["blogId"], 12345)
        self.assertEqual(args["date"], "2026-12-13T03:35:00+03:00")
        self.assertEqual(info["media"], [])
        self.assertEqual(info["text"], "Текстовая публикация")
        self.assertEqual(info["providers"], [{"network": "gmb", "gmbData": {"type": "publication"}}])
        self.assertEqual(info["publicationDate"], {
            "dateTime": "2026-12-13T03:35:00",
            "timezone": "Europe/Moscow",
        })

    def test_validates_gbp_mp4_container_and_size(self):
        mp4 = b"\x00\x00\x00\x18ftypisom" + b"0" * 2048
        result = validate_gbp_video_bytes(mp4, "video/mp4")
        self.assertEqual(result["size_bytes"], len(mp4))
        with self.assertRaisesRegex(ValueError, "контейнера"):
            validate_gbp_video_bytes(b"not-a-video" * 200, "video/mp4")
        with self.assertRaisesRegex(ValueError, "75 МБ"):
            validate_gbp_video_bytes(b"0" * (75 * 1024 * 1024 + 1), "video/mp4")

    def test_media_checksum_is_part_of_delivery_fingerprint(self):
        common = ("job-1", "brand-1", "2026-12-13T00:35:00+00:00", "Текст")
        self.assertNotEqual(
            request_fingerprint(*common, media_sha256="a" * 64),
            request_fingerprint(*common, media_sha256="b" * 64),
        )

    def test_finds_documented_scheduling_tool_name(self):
        self.assertIs(find_scheduling_tool([self.tool]), self.tool)

    def test_extracts_metricool_planner_url(self):
        result = parse_schedule_result({
            "content": [{
                "type": "text",
                "text": '{"plannerUrl":"https://app.metricool.com/planner/123","id":456}',
            }]
        })
        self.assertEqual(result["planner_url"], "https://app.metricool.com/planner/123")
        self.assertEqual(result["post_id"], "456")


if __name__ == "__main__":
    unittest.main()
