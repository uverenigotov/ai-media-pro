from __future__ import annotations

import unittest
from unittest.mock import patch

from social_connector import (
    AdapterUnavailableError,
    get_connection_state,
    get_platform,
    list_platforms,
    verify_connection,
)


class SocialConnectorRegistryTests(unittest.TestCase):
    def test_platform_ids_match_existing_publishing_platforms(self):
        from publishing.store import PLATFORMS

        registered = {item["platform_id"] for item in list_platforms()}
        self.assertEqual(registered, set(PLATFORMS))

    def test_telegram_uses_existing_publishing_credentials_without_network(self):
        with patch("publishing.telegram.is_telegram_configured", return_value=True):
            state = get_connection_state("telegram")
        self.assertEqual(state["status"], "credentials_present_unverified")
        self.assertTrue(state["credentials_present"])
        self.assertFalse(state["verified"])
        self.assertFalse(state["network_checked"])

    def test_telegram_unconfigured_state_is_explicit(self):
        with patch("publishing.telegram.is_telegram_configured", return_value=False):
            state = get_connection_state("telegram")
        self.assertEqual(state["status"], "not_configured")
        self.assertFalse(state["credentials_present"])

    def test_explicit_telegram_verification_delegates_to_existing_adapter(self):
        expected = {"bot_username": "test_bot", "chat_title": "Test channel", "can_publish": True}
        with patch("publishing.telegram.verify_telegram_connection", return_value=expected) as verify:
            result = verify_connection("telegram")
        verify.assert_called_once_with()
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["network_checked"])
        self.assertEqual(result["details"], expected)

    def test_vk_credentials_are_reported_without_network(self):
        with patch("social_connector.vk.is_vk_configured", return_value=True):
            state = get_connection_state("vk")
        self.assertEqual(state["status"], "credentials_present_unverified")
        self.assertTrue(state["credentials_present"])
        self.assertFalse(state["network_checked"])

    def test_vk_verification_delegates_to_read_only_adapter(self):
        expected = {"account_type": "community", "account_id": 123, "can_publish": False}
        with patch("social_connector.vk.verify_vk_connection", return_value=expected) as verify:
            result = verify_connection("vk")
        verify.assert_called_once_with()
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["network_checked"])
        self.assertFalse(result["can_publish"])
        self.assertEqual(result["details"], expected)

    def test_registry_does_not_claim_unimplemented_platforms_are_connected(self):
        for platform_id in ("instagram", "facebook", "youtube", "tiktok", "google_business_profile"):
            state = get_connection_state(platform_id)
            self.assertIn(state["status"], {"manual_handoff", "adapter_not_implemented"})
            self.assertFalse(state["verified"])

    def test_unknown_platform_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Неизвестная площадка"):
            get_platform("not-a-platform")
        with self.assertRaisesRegex(ValueError, "Неизвестная площадка"):
            get_connection_state("not-a-platform")


if __name__ == "__main__":
    unittest.main()
