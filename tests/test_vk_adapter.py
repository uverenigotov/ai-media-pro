from __future__ import annotations

import json
import unittest
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from social_connector.vk import (
    VkAdapterError,
    clear_vk_id_tokens,
    consume_vk_id_pending_auth,
    create_vk_id_authorization,
    exchange_vk_id_code,
    get_vk_id_cached_profile,
    get_vk_id_tokens,
    get_vk_community_token_permissions,
    publish_vk_community_post,
    refresh_vk_id_tokens,
    store_vk_id_pending_auth,
    store_vk_id_tokens,
    vk_id_user_info,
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


    def test_vk_id_authorization_uses_pkce_s256_and_registered_callback(self):
        auth = create_vk_id_authorization()
        query = parse_qs(urlsplit(auth["authorization_url"]).query)
        self.assertEqual(query["client_id"], ["54734622"])
        self.assertEqual(query["response_type"], ["code"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(query["state"], [auth["state"]])
        self.assertEqual(query["redirect_uri"], [auth["redirect_uri"]])
        self.assertGreaterEqual(len(auth["code_verifier"]), 43)
        self.assertLessEqual(len(auth["code_verifier"]), 128)
        self.assertNotIn(auth["code_verifier"], auth["authorization_url"])


    def test_vk_id_media_authorization_requests_photos_and_videos_scopes(self):
        auth = create_vk_id_authorization(scope="vkid.personal_info photos videos")
        query = parse_qs(urlsplit(auth["authorization_url"]).query)
        self.assertEqual(query["scope"], ["vkid.personal_info photos videos"])
        self.assertEqual(auth["scope"], "vkid.personal_info photos videos")

    def test_vk_id_pending_state_is_server_side_one_time_and_expiring(self):
        auth = create_vk_id_authorization()
        store_vk_id_pending_auth(auth)
        pending = consume_vk_id_pending_auth(auth["state"])
        self.assertEqual(pending["code_verifier"], auth["code_verifier"])
        self.assertIsNone(consume_vk_id_pending_auth(auth["state"]))

    def test_vk_id_tokens_are_cached_server_side_and_can_be_cleared(self):
        tokens = {
            "access_token": "access-secret",
            "refresh_token": "refresh-secret",
            "expires_at": 9999999999,
        }
        profile = {"account_id": "69001940", "account_name": "Parfilov Tu"}
        store_vk_id_tokens(tokens, profile)
        self.assertEqual(get_vk_id_tokens(), tokens)
        self.assertEqual(get_vk_id_cached_profile(), profile)
        clear_vk_id_tokens()
        self.assertIsNone(get_vk_id_tokens())
        self.assertIsNone(get_vk_id_cached_profile())

    def test_vk_id_code_exchange_validates_state_and_keeps_tokens_server_side(self):
        captured = {}

        def fake_open(request, timeout):
            captured["url"] = request.full_url
            captured["body"] = parse_qs(request.data.decode("utf-8"))
            captured["method"] = request.get_method()
            return FakeResponse({
                "state": "expected-state",
                "access_token": "access-secret",
                "refresh_token": "refresh-secret",
                "expires_in": 3600,
            })

        result = exchange_vk_id_code(
            code="one-time-code",
            device_id="device-123",
            state="expected-state",
            expected_state="expected-state",
            code_verifier="v" * 64,
            client_id="54734622",
            redirect_uri="https://example.test/callback",
            opener=fake_open,
        )
        query = parse_qs(urlsplit(captured["url"]).query)
        self.assertEqual(query["grant_type"], ["authorization_code"])
        self.assertEqual(query["client_id"], ["54734622"])
        self.assertEqual(query["device_id"], ["device-123"])
        self.assertEqual(query["code_verifier"], ["v" * 64])
        self.assertEqual(query["state"], ["expected-state"])
        self.assertEqual(captured["body"]["code"], ["one-time-code"])
        self.assertEqual(result["refresh_token"], "refresh-secret")
        self.assertGreater(result["expires_at"], 0)

    def test_vk_id_code_exchange_rejects_state_mismatch_before_network(self):
        called = []

        def fake_open(request, timeout):
            called.append(True)
            return FakeResponse({})

        with self.assertRaisesRegex(VkAdapterError, "state"):
            exchange_vk_id_code(
                code="code",
                device_id="device",
                state="attacker-state",
                expected_state="expected-state",
                code_verifier="v" * 64,
                opener=fake_open,
            )
        self.assertEqual(called, [])

    def test_vk_id_user_info_accepts_only_expected_profile(self):
        def fake_open(request, timeout):
            self.assertIn("client_id=54734622", request.full_url)
            self.assertEqual(
                parse_qs(request.data.decode("utf-8"))["access_token"],
                ["access-secret"],
            )
            return FakeResponse({
                "user": {
                    "user_id": "69001940",
                    "first_name": "Parfilov",
                    "last_name": "Tu",
                }
            })

        profile = vk_id_user_info("access-secret", opener=fake_open)
        self.assertEqual(profile["account_id"], "69001940")
        self.assertEqual(profile["account_name"], "Parfilov Tu")
        self.assertFalse(profile["can_publish"])

    def test_vk_id_user_info_rejects_another_vk_account(self):
        def fake_open(request, timeout):
            return FakeResponse({"user": {"user_id": "123", "first_name": "Other"}})

        with self.assertRaisesRegex(VkAdapterError, "другой VK-профиль"):
            vk_id_user_info("access-secret", opener=fake_open)

    def test_vk_id_refresh_rotates_tokens_and_checks_state(self):
        captured = {}

        def fake_open(request, timeout):
            captured["url"] = request.full_url
            captured["body"] = parse_qs(request.data.decode("utf-8"))
            query = parse_qs(urlsplit(request.full_url).query)
            return FakeResponse({
                "state": query["state"][0],
                "access_token": "new-access",
                "refresh_token": "new-refresh",
                "expires_in": 3600,
            })

        result = refresh_vk_id_tokens(
            refresh_token="old-refresh",
            device_id="device-123",
            opener=fake_open,
        )
        self.assertEqual(captured["body"]["refresh_token"], ["old-refresh"])
        self.assertEqual(result["access_token"], "new-access")
        self.assertEqual(result["refresh_token"], "new-refresh")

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
        

    def test_community_token_permissions_are_read_only_and_normalized(self):
        captured = {}

        def fake_open(request, timeout):
            captured["url"] = request.full_url
            captured["body"] = parse_qs(request.data.decode("utf-8"))
            captured["authorization"] = request.get_header("Authorization")
            return FakeResponse({
                "response": {
                    "mask": 23,
                    "permissions": [
                        {"name": "messages", "setting": 1},
                        {"name": "wall", "setting": 1},
                        {"name": "photos", "setting": 0},
                    ],
                }
            })

        result = get_vk_community_token_permissions(
            token="community-secret", opener=fake_open
        )
        self.assertIn("/method/groups.getTokenPermissions", captured["url"])
        self.assertEqual(captured["body"]["v"], ["5.199"])
        self.assertEqual(captured["authorization"], "Bearer community-secret")
        self.assertEqual(
            [(item["name"], item["enabled"]) for item in result["permissions"]],
            [("messages", True), ("wall", True), ("photos", False)],
        )
        self.assertNotIn("community-secret", str(result))

    def test_community_text_post_uses_wall_permission_and_group_identity(self):
        calls = []

        def fake_open(request, timeout):
            params = parse_qs((request.data or b"").decode("utf-8"))
            calls.append((request.full_url, params, request.get_header("Authorization")))
            if "groups.getTokenPermissions" in request.full_url:
                return FakeResponse({"response": {"permissions": [
                    {"name": "wall", "setting": 1},
                ]}})
            if "groups.getById" in request.full_url:
                return FakeResponse({"response": [{
                    "id": 456, "name": "AI VK MEDIA", "screen_name": "ai_vk_media",
                }]})
            if "wall.post" in request.full_url:
                return FakeResponse({"response": {"post_id": 987}})
            raise AssertionError("Unexpected VK API method")

        result = publish_vk_community_post(
            message="Проверочный текст",
            token="community-secret",
            group_domain="ai_vk_media",
            guid="job-guid-123",
            opener=fake_open,
        )
        self.assertEqual(result["group_id"], "456")
        self.assertEqual(result["post_id"], 987)
        self.assertEqual(result["url"], "https://vk.com/wall-456_987")
        post_call = next(item for item in calls if "wall.post" in item[0])
        self.assertEqual(post_call[1]["owner_id"], ["-456"])
        self.assertEqual(post_call[1]["from_group"], ["1"])
        self.assertEqual(post_call[1]["message"], ["Проверочный текст"])
        self.assertEqual(post_call[1]["guid"], ["job-guid-123"])
        self.assertEqual(post_call[2], "Bearer community-secret")
        self.assertNotIn("community-secret", str(result))

    def test_community_text_post_stops_when_wall_permission_is_missing(self):
        methods = []

        def fake_open(request, timeout):
            methods.append(request.full_url)
            return FakeResponse({"response": {"permissions": [
                {"name": "wall", "setting": 0},
            ]}})

        with self.assertRaisesRegex(VkAdapterError, "нет разрешения"):
            publish_vk_community_post(
                message="Не должно быть отправлено",
                token="community-secret",
                opener=fake_open,
            )
        self.assertEqual(len(methods), 1)
        self.assertIn("groups.getTokenPermissions", methods[0])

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


    def test_http_401_is_reported_as_auth_error_without_leaking_credentials(self):
        token = "private-vk-token"

        def fake_open(request, timeout):
            body = json.dumps({
                "error": {"error_code": 5, "error_msg": "invalid access token"}
            }).encode("utf-8")
            raise HTTPError(request.full_url, 401, "Unauthorized", {}, BytesIO(body))

        with self.assertRaisesRegex(VkAdapterError, "недействителен, истёк") as caught:
            verify_vk_connection(token=token, opener=fake_open)
        self.assertNotIn(token, str(caught.exception))

    def test_http_403_has_permission_diagnostic(self):
        def fake_open(request, timeout):
            raise HTTPError(request.full_url, 403, "Forbidden", {}, BytesIO(b"{}"))

        with self.assertRaisesRegex(VkAdapterError, "недостаточно прав"):
            verify_vk_connection(token="private-vk-token", opener=fake_open)
