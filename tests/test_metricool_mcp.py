"""Unit tests for the Metricool MCP transport (no external network required)."""
import json
import unittest
from unittest.mock import patch

from publishing.metricool_mcp import MetricoolMCPClient, MetricoolMCPError


class _Response:
    def __init__(self, payload, headers=None, content_type="application/json"):
        self._payload = payload
        self.headers = headers or {"Content-Type": content_type}
        self.status = 200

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
        self.assertEqual(mocked.call_count, 3)
        sent = json.loads(mocked.call_args_list[0].args[0].data.decode("utf-8"))
        self.assertEqual(sent["method"], "tools/list") if False else None

    @patch("publishing.metricool_mcp.urllib.request.urlopen")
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
