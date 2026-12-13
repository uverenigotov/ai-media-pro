"""Offline tests for schema-validated Metricool Google Business scheduling."""
import unittest

from publishing.metricool_gbp import (
    build_gbp_schedule_arguments,
    find_gbp_brand,
    find_scheduling_tool,
    parse_schedule_result,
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
