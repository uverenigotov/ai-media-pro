from __future__ import annotations

import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from social_connector.vk import VkAdapterError
from social_connector.vk_api_oauth import (
    create_vk_api_authorization,
    exchange_vk_api_code,
    get_legacy_vk_api_access_token,
    is_legacy_vk_api_access_token_configured,
    verify_vk_api_user_token,
)


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class VkApiOAuthTests(unittest.TestCase):
    def test_authorization_requests_user_photo_and_video_permissions(self):
        def secret(name):
            return {
                "SOCIAL_CONNECTOR_VK_API_CLIENT_ID": "123456",
                "SOCIAL_CONNECTOR_VK_API_CLIENT_SECRET": "client-secret",
                "SOCIAL_CONNECTOR_VK_API_REDIRECT_URI": "https://example.test/callback",
            }.get(name, "")

        with patch("social_connector.vk_api_oauth._secret_value", side_effect=secret):
            request = create_vk_api_authorization()

        query = parse_qs(urlparse(request["authorization_url"]).query)
        self.assertEqual(query["response_type"], ["code"])
        self.assertEqual(query["scope"], ["photos,video,offline"])
        self.assertEqual(query["redirect_uri"], ["https://example.test/callback"])
        self.assertTrue(request["state"])

    def test_exchange_checks_state_and_returns_user_token(self):
        calls = []

        def opener(request, timeout):
            calls.append(request)
            return _Response({"access_token": "vk-user-token", "user_id": 69001940, "expires_in": 0})

        result = exchange_vk_api_code(
            code="one-time-code",
            state="same-state",
            expected_state="same-state",
            client_id="123456",
            client_secret="client-secret",
            redirect_uri="https://example.test/callback",
            opener=opener,
        )
        self.assertEqual(result["access_token"], "vk-user-token")
        self.assertEqual(result["user_id"], "69001940")
        self.assertEqual(result["expires_at"], 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(parse_qs(urlparse(calls[0].full_url).query)["client_secret"], ["client-secret"])

    def test_exchange_rejects_mismatched_state_before_network(self):
        with self.assertRaisesRegex(VkAdapterError, "state"):
            exchange_vk_api_code(
                code="code",
                state="wrong",
                expected_state="expected",
                client_id="123",
                client_secret="secret",
                redirect_uri="https://example.test/callback",
                opener=lambda *args, **kwargs: self.fail("network must not be called"),
            )

    def test_legacy_user_token_is_read_from_existing_secret_without_exposure(self):
        with patch("social_connector.vk_api_oauth._secret_value", return_value="legacy-user-token") as secret:
            self.assertTrue(is_legacy_vk_api_access_token_configured())
            self.assertEqual(get_legacy_vk_api_access_token(), "legacy-user-token")
            secret.assert_any_call("SOCIAL_CONNECTOR_VK_ACCESS_TOKEN")

    def test_user_token_must_match_expected_vk_account(self):
        def opener(request, timeout):
            return _Response({"response": [{
                "id": 69001940, "first_name": "Test", "last_name": "User"
            }]})

        profile = verify_vk_api_user_token(
            {"access_token": "token", "user_id": "69001940"},
            expected_user_id="69001940",
            opener=opener,
        )
        self.assertEqual(profile["account_id"], "69001940")
        self.assertEqual(profile["auth_type"], "vk_api_user")

    def test_wrong_vk_account_is_rejected(self):
        def opener(request, timeout):
            return _Response({"response": [{
                "id": 123, "first_name": "Other", "last_name": "User"
            }]})

        with self.assertRaisesRegex(VkAdapterError, "другой VK-профиль"):
            verify_vk_api_user_token(
                {"access_token": "token", "user_id": "123"},
                expected_user_id="69001940",
                opener=opener,
            )


if __name__ == "__main__":
    unittest.main()
