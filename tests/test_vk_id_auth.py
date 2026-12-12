from __future__ import annotations

import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from social_connector.vk import create_vk_id_authorization


class VkIdAuthorizationTests(unittest.TestCase):
    def test_default_authorization_requests_profile_and_media_scopes_together(self):
        with patch.dict(os.environ, {
            "SOCIAL_CONNECTOR_VK_SCOPE": "",
            "SOCIAL_CONNECTOR_VK_CLIENT_ID": "54734622",
            "SOCIAL_CONNECTOR_VK_REDIRECT_URI": "https://example.com/callback",
        }, clear=False):
            auth = create_vk_id_authorization()

        scopes = set(parse_qs(urlparse(auth["authorization_url"]).query)["scope"][0].split())
        self.assertTrue({"vkid.personal_info", "photos", "videos"}.issubset(scopes))
        self.assertEqual(set(auth["scope"].split()), scopes)
        self.assertTrue(auth["state"])
        self.assertTrue(auth["code_verifier"])

    def test_explicit_scope_override_is_preserved(self):
        auth = create_vk_id_authorization(scope="vkid.personal_info photos videos")
        self.assertEqual(auth["scope"], "vkid.personal_info photos videos")


if __name__ == "__main__":
    unittest.main()
