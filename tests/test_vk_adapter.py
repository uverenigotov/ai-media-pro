from __future__ import annotations

import json
import unittest
from urllib.parse import parse_qs

from social_connector.vk import (\n    VkAdapterError,\n    poll_vk_community_longpoll_once,\n    start_vk_community_longpoll_session,\n    verify_vk_connection,\n)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class VkAdapterTests(unittest.TestCase):
    def test_read_only_user_check_uses_vk_api_and_does_not_publish(self):
        captured = {}

        def fake_open(request, timeout):
            captured["url"] = request.full_url
            captured["method"] = request.get_method()
            captured["params"] = parse_qs(request.data.decode("utf-8"))
            captured["timeout"] = timeout
            return FakeResponse({"response": [{"id": 77, "first_name": "Test", "last_name": "User", "screen_name": "test_user"}]})

        result = verify_vk_connection(token="vk-test-token", api_version="5.199", opener=fake_open)
        self.assertEqual(result["account_id"], 77)
        self.assertEqual(result["account_name"], "Test User")
        self.assertFalse(result["can_publish"])
        self.assertIn("/method/users.get", captured["url"])
        self.assertEqual(captured["method"], "POST")
        self.assertEqual(captured["params"]["access_token"], ["vk-test-token"])
        self.assertEqual(captured["params"]["v"], ["5.199"])

    def test_read_only_community_check_uses_groups_get_by_id(self):
        def fake_open(request, timeout):
            return FakeResponse({"response": [{"id": 123, "name": "Test community", "screen_name": "test_group"}]})

        result = verify_vk_connection(token="vk-test-token", group_id="123", opener=fake_open)
        self.assertEqual(result["account_type"], "community")
        self.assertEqual(result["account_name"], "Test community")
        self.assertFalse(result["can_publish"])

    def test_invalid_token_error_is_safe(self):
        def fake_open(request, timeout):
            return FakeResponse({"error": {"error_code": 5, "error_msg": "private token details"}})

        with self.assertRaisesRegex(VkAdapterError, "недействителен или истёк") as caught:
            verify_vk_connection(token="vk-test-token", opener=fake_open)
        self.assertNotIn("vk-test-token", str(caught.exception))
        self.assertNotIn("private token details", str(caught.exception))

    def test_missing_token_fails_without_network(self):
        with self.assertRaisesRegex(VkAdapterError, "SOCIAL_CONNECTOR_VK_ACCESS_TOKEN"):
            verify_vk_connection(token="")
        

if __name__ == "__main__":
    unittest.main()
