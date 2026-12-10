from __future__ import annotations

import json
import unittest
from urllib.parse import parse_qs

from social_connector.vk import (
    VkAdapterError,
    poll_vk_community_longpoll_once,
    start_vk_community_longpoll_session,
    verify_vk_connection,
)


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
            captured["authorization"] = request.get_header("Authorization")
            return FakeResponse({"response": [{"id": 69001940, "first_name": "Test", "last_name": "User", "screen_name": "test_user"}]})

        result = verify_vk_connection(token="vk-test-token", api_version="5.199", opener=fake_open)
        self.assertEqual(result["account_id"], 69001940)
        self.assertEqual(result["account_name"], "Test User")
        self.assertFalse(result["can_publish"])
        self.assertTrue(captured["url"].startswith("https://api.vk.ru/"))
        self.assertIn("/method/users.get", captured["url"])
        self.assertEqual(captured["method"], "POST")
        self.assertEqual(captured["authorization"], "Bearer vk-test-token")
        self.assertNotIn("access_token", captured["params"])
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
        

    def test_community_longpoll_resolves_domain_and_receives_incoming_message(self):
        def fake_open(request, timeout):
            if "/method/groups.getById" in request.full_url:
                return FakeResponse({"response": [{"id": 456, "name": "AI VK MEDIA", "screen_name": "ai_vk_media"}]})
            if "/method/groups.getLongPollServer" in request.full_url:
                return FakeResponse({"response": {"server": "https://lp.vk.com/whp/test", "key": "temporary-key", "ts": "10"}})
            return FakeResponse({
                "ts": "11",
                "updates": [{
                    "type": "message_new",
                    "event_id": "evt-1",
                    "group_id": 456,
                    "object": {"message": {
                        "id": 9, "from_id": 77, "peer_id": 77, "date": 123,
                        "text": "Проверка AI VK MEDIA", "out": 0,
                        "attachments": [{"type": "photo"}],
                    }},
                }],
            })

        session = start_vk_community_longpoll_session(
            token="community-token", group_domain="ai_vk_media", opener=fake_open
        )
        self.assertEqual(session["group_id"], "456")
        self.assertEqual(session["group_name"], "AI VK MEDIA")
        events = poll_vk_community_longpoll_once(session, wait=0, opener=fake_open)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["text"], "Проверка AI VK MEDIA")
        self.assertEqual(events[0]["attachments"], ["photo"])
        self.assertEqual(session["ts"], "11")
        self.assertNotIn("temporary-key", str(events))

    def test_community_longpoll_ignores_outgoing_and_non_message_events(self):
        session = {"server": "https://lp.vk.com/test", "key": "k", "ts": "1", "group_id": "456"}

        def fake_open(request, timeout):
            return FakeResponse({
                "ts": "2",
                "updates": [
                    {"type": "message_new", "object": {"message": {"text": "out", "out": 1}}},
                    {"type": "wall_post_new", "object": {"text": "ignore"}},
                ],
            })

        self.assertEqual(poll_vk_community_longpoll_once(session, wait=0, opener=fake_open), [])

    def test_community_longpoll_requires_community_token(self):
        with self.assertRaisesRegex(VkAdapterError, "SOCIAL_CONNECTOR_VK_COMMUNITY_TOKEN"):
            start_vk_community_longpoll_session(token="")


if __name__ == "__main__":
    unittest.main()
