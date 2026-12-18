from __future__ import annotations

import os
import sys
import types
import unittest
from unittest.mock import patch

from publishing.media_store import _secret_value
from publishing.telegram import _secret_value as telegram_secret_value
from social_connector.vk import _secret_value as vk_secret_value
from social_connector.vk_token_store import _secret_value as vk_store_secret_value


class PublishingSecretPrecedenceTests(unittest.TestCase):
    def test_streamlit_secret_takes_precedence_over_stale_environment_value(self):
        fake_streamlit = types.SimpleNamespace(
            secrets={"PUBLISHING_STORAGE_PROVIDER": "yandex_disk"}
        )
        with patch.dict(
            os.environ,
            {"PUBLISHING_STORAGE_PROVIDER": "local"},
            clear=False,
        ), patch.dict(sys.modules, {"streamlit": fake_streamlit}):
            self.assertEqual(
                _secret_value("PUBLISHING_STORAGE_PROVIDER", "local"),
                "yandex_disk",
            )

    def test_environment_is_used_when_streamlit_secret_is_missing(self):
        fake_streamlit = types.SimpleNamespace(secrets={})
        with patch.dict(
            os.environ,
            {"PUBLISHING_STORAGE_PROVIDER": "local"},
            clear=False,
        ), patch.dict(sys.modules, {"streamlit": fake_streamlit}):
            self.assertEqual(
                _secret_value("PUBLISHING_STORAGE_PROVIDER", "fallback"),
                "local",
            )

    def test_default_is_used_when_secret_and_environment_are_missing(self):
        fake_streamlit = types.SimpleNamespace(secrets={})
        with patch.dict(
            os.environ,
            {},
            clear=False,
        ), patch.dict(sys.modules, {"streamlit": fake_streamlit}):
            with patch.dict(os.environ, {"PUBLISHING_STORAGE_PROVIDER": ""}):
                self.assertEqual(
                    _secret_value("PUBLISHING_STORAGE_PROVIDER", "local"),
                    "local",
                )


    def test_telegram_secret_takes_precedence_over_stale_environment_value(self):
        fake_streamlit = types.SimpleNamespace(
            secrets={"PUBLISHING_TELEGRAM_BOT_TOKEN": "streamlit-token"}
        )
        with patch.dict(
            os.environ,
            {"PUBLISHING_TELEGRAM_BOT_TOKEN": "stale-environment-token"},
            clear=False,
        ), patch.dict(sys.modules, {"streamlit": fake_streamlit}):
            self.assertEqual(
                telegram_secret_value("PUBLISHING_TELEGRAM_BOT_TOKEN"),
                "streamlit-token",
            )

    def test_telegram_environment_is_fallback_when_streamlit_secret_missing(self):
        fake_streamlit = types.SimpleNamespace(secrets={})
        with patch.dict(
            os.environ,
            {"PUBLISHING_TELEGRAM_CHAT_ID": "-100123"},
            clear=False,
        ), patch.dict(sys.modules, {"streamlit": fake_streamlit}):
            self.assertEqual(
                telegram_secret_value("PUBLISHING_TELEGRAM_CHAT_ID"),
                "-100123",
            )


if __name__ == "__main__":
    unittest.main()


    def test_vk_streamlit_secret_takes_precedence_over_stale_environment_value(self):
        fake_streamlit = types.SimpleNamespace(
            secrets={"SOCIAL_CONNECTOR_VK_COMMUNITY_TOKEN": "current-vk-secret"}
        )
        with patch.dict(
            os.environ,
            {"SOCIAL_CONNECTOR_VK_COMMUNITY_TOKEN": "stale-vk-secret"},
            clear=False,
        ), patch.dict(sys.modules, {"streamlit": fake_streamlit}):
            self.assertEqual(
                vk_secret_value("SOCIAL_CONNECTOR_VK_COMMUNITY_TOKEN"),
                "current-vk-secret",
            )
            self.assertEqual(
                vk_store_secret_value("SOCIAL_CONNECTOR_VK_COMMUNITY_TOKEN"),
                "current-vk-secret",
            )

    def test_vk_environment_is_fallback_when_streamlit_secret_is_missing(self):
        fake_streamlit = types.SimpleNamespace(secrets={})
        with patch.dict(
            os.environ,
            {"SOCIAL_CONNECTOR_VK_TOKEN_ENCRYPTION_KEY": "environment-fallback"},
            clear=False,
        ), patch.dict(sys.modules, {"streamlit": fake_streamlit}):
            self.assertEqual(
                vk_store_secret_value("SOCIAL_CONNECTOR_VK_TOKEN_ENCRYPTION_KEY"),
                "environment-fallback",
            )
