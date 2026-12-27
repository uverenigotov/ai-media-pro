"""Unit tests for the Metricool MCP transport (no external network required)."""
import json
import unittest
from unittest.mock import patch

from publishing.metricool_mcp import MetricoolMCPClient, MetricoolMCPError


class _Response:
    def __init__(self, payload, headers=None):
        self._payload = payload
        self.headers = headers or {"Content-Type": "application/json"}

    def read(self):
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class MetricoolMCPClientTests(unittest.TestCase):
    def test_requires_https(self):
        with self.assertRaises(ValueError):
            MetricoolMCPClient("secret", endpoint="http://example.test/mcp")

    def test_missing_token_fails_without_network(self):
        client = MetricoolMCPClient("")
        with self.assertRaisesRegex(MetricoolMCPError, "not authorized"):
            client.list_tools()

    @patch("publishing.metricool_mcp.urllib.request.urlopen")
    def test_initializes_and_lists_tools(self, mocked):
        mocked.side_effect = [
            _Response({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}}),
            _Response({}),  # initialized notification
            _Response({"jsonrpc": "2.0", "id": 2, "result": {"tools": [
                {"name": "get_brand_settings", "inputSchema": {"type": "object"}}
            ]}}),
        ]
        client = MetricoolMCPClient("test-token")
        tools = client.list_tools()
        self.assertEqual([tool.name for tool in tools], ["get_brand_settings"])
        # A Streamlit rerun reuses discovery instead of issuing another tools/list RPC.
        self.assertEqual(client.list_tools(), tools)
        self.assertEqual(mocked.call_count, 3)

        first_request = mocked.call_args_list[0].args[0]
        self.assertEqual(
            json.loads(first_request.data.decode("utf-8"))["method"],
            "initialize",
        )
        self.assertEqual(first_request.get_header("Authorization"), "Bearer test-token")

        third_request = mocked.call_args_list[2].args[0]
        self.assertEqual(
            json.loads(third_request.data.decode("utf-8"))["method"],
            "tools/list",
        )

    def test_google_business_profile_maps_to_gmb_provider(self):
        brand = {"networksData": {"gbpData": "accounts/1/locations/2"}}
        self.assertEqual(
            MetricoolMCPClient.connected_networks(brand),
            {"gmb"},
        )
        self.assertTrue(MetricoolMCPClient.is_provider_connected(brand, "gmb"))
        self.assertFalse(MetricoolMCPClient.is_provider_connected(brand, "facebook"))

    def test_parse_brands_reads_metricool_mcp_text_payload(self):
        result = {
            "content": [{
                "type": "text",
                "text": json.dumps({
                    "data": [{
                        "id": 123,
                        "label": "Армавиртелеремонт",
                        "networksData": {"gbpData": "accounts/1/locations/2"},
                    }]
                }, ensure_ascii=False),
            }]
        }
        brands = MetricoolMCPClient.parse_brands(result)
        self.assertEqual(brands[0]["label"], "Армавиртелеремонт")
        self.assertTrue(MetricoolMCPClient.is_provider_connected(brands[0], "gmb"))

    @patch("publishing.metricool_mcp.urllib.request.urlopen")

    def test_tool_error_includes_text_content_detail(self):
        client = MetricoolMCPClient("test-token")
        client.list_tools = lambda: [type("Tool", (), {"name": "createScheduledPost"})()]
        client._rpc = lambda *args, **kwargs: {"result": {
            "isError": True,
            "content": [{"type": "text", "text": "Caption exceeds the platform limit."}],
        }}
        with self.assertRaisesRegex(MetricoolMCPError, "Caption exceeds the platform limit"):
            client.call_tool("createScheduledPost", {})

    def test_tool_error_reads_structured_content_and_redacts_secrets(self):
        client = MetricoolMCPClient("test-token")
        client.list_tools = lambda: [type("Tool", (), {"name": "createScheduledPost"})()]
        client._rpc = lambda *args, **kwargs: {"result": {
            "isError": True,
            "structuredContent": {"error": "Authorization failed: Bearer test-token"},
        }}
        with self.assertRaises(MetricoolMCPError) as caught:
            client.call_tool("createScheduledPost", {})
        self.assertIn("Authorization failed", str(caught.exception))
        self.assertNotIn("test-token", str(caught.exception))
        self.assertIn("[REDACTED]", str(caught.exception))

    def test_tool_error_without_detail_keeps_generic_fallback(self):
        client = MetricoolMCPClient("test-token")
        client.list_tools = lambda: [type("Tool", (), {"name": "createScheduledPost"})()]
        client._rpc = lambda *args, **kwargs: {"result": {"isError": True}}
        with self.assertRaisesRegex(MetricoolMCPError, "reported an error"):
            client.call_tool("createScheduledPost", {})

    def test_server_error_body_is_not_exposed(self, mocked):
        import urllib.error
        mocked.side_effect = urllib.error.HTTPError(
            "https://ai.metricool.com/mcp", 401, "Unauthorized", {}, None
        )
        client = MetricoolMCPClient("expired-token")
        with self.assertRaisesRegex(MetricoolMCPError, "expired"):
            client.list_tools()


if __name__ == "__main__":
    unittest.main()
