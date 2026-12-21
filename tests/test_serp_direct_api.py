from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from serp_monitor.direct_api import (
    YandexDirectAPIError,
    YandexDirectClient,
    YandexDirectConfig,
    is_archived_campaign,
)


class _FakeResponse:
    def __init__(self, body, headers=None):
        self._body = body
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self._body).encode("utf-8")


class YandexDirectClientTests(unittest.TestCase):
    def setUp(self):
        self.client = YandexDirectClient(
            YandexDirectConfig(token="secret-token", client_login="agency-client")
        )

    @patch("serp_monitor.direct_api.urlopen")
    def test_get_campaigns_uses_read_only_get_and_auth_headers(self, mocked):
        mocked.return_value = _FakeResponse(
            {"result": {"Campaigns": [{"Id": 123, "Name": "Test", "State": "ON", "Status": "ACCEPTED"}]}},
            {"RequestId": "request-1"},
        )
        campaigns = self.client.get_campaigns()
        self.assertEqual(campaigns[0]["Id"], 123)
        request = mocked.call_args.args[0]
        self.assertEqual(request.method, "POST")
        self.assertIn("/campaigns", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-token")
        self.assertEqual(request.get_header("Client-login"), "agency-client")
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["method"], "get")
        self.assertEqual(payload["params"]["FieldNames"], ["Id", "Name", "State", "Status"])

    @patch("serp_monitor.direct_api.urlopen")
    def test_api_error_does_not_expose_token(self, mocked):
        mocked.return_value = _FakeResponse({"error": {"error_code": 54, "error_detail": "Access denied"}})
        with self.assertRaises(YandexDirectAPIError) as caught:
            self.client.get_campaigns()
        self.assertIn("Access denied", str(caught.exception))
        self.assertNotIn("secret-token", str(caught.exception))
        self.assertEqual(caught.exception.api_code, 54)

    def test_config_reads_streamlit_secrets_without_exposing_values(self):
        config = YandexDirectConfig.from_env(
            {"YANDEX_DIRECT_TOKEN": "streamlit-secret", "YANDEX_DIRECT_CLIENT_LOGIN": "client-login"}
        )
        self.assertEqual(config.token, "streamlit-secret")
        self.assertEqual(config.client_login, "client-login")

    def test_config_accepts_legacy_serp_secret_name(self):
        config = YandexDirectConfig.from_env({"SERP_YANDEX_DIRECT_TOKEN": "legacy-secret"})
        self.assertEqual(config.token, "legacy-secret")

    @patch.dict("os.environ", {"SERP_YANDEX_DIRECT_TOKEN": "legacy-env-secret"}, clear=True)
    def test_config_accepts_legacy_environment_variable(self):
        config = YandexDirectConfig.from_env()
        self.assertEqual(config.token, "legacy-env-secret")

    def test_canonical_secret_takes_precedence_over_legacy_alias(self):
        config = YandexDirectConfig.from_env({
            "YANDEX_DIRECT_TOKEN": "canonical-secret",
            "SERP_YANDEX_DIRECT_TOKEN": "legacy-secret",
        })
        self.assertEqual(config.token, "canonical-secret")

    def test_empty_token_is_rejected(self):
        with self.assertRaises(ValueError):
            YandexDirectClient(YandexDirectConfig(token=" "))


    @patch("serp_monitor.direct_api.urlopen")
    def test_archived_campaign_detection_uses_state_field(self):
        self.assertTrue(is_archived_campaign({"State": "ARCHIVED"}))
        self.assertTrue(is_archived_campaign({"State": "archived"}))
        self.assertFalse(is_archived_campaign({"State": "ON"}))
        self.assertFalse(is_archived_campaign({"Status": "ARCHIVED"}))

    @patch("serp_monitor.direct_api.urlopen")
    def test_update_campaign_name_blocks_archived_campaign_before_network_call(self, mocked):
        with self.assertRaisesRegex(ValueError, "заархивированную кампанию"):
            self.client.update_campaign_name(
                123, "New name", confirmed=True, campaign_state="ARCHIVED"
            )
        mocked.assert_not_called()

    def test_update_campaign_name_requires_explicit_confirmation(self, mocked):
        with self.assertRaises(ValueError):
            self.client.update_campaign_name(123, "New name")
        mocked.assert_not_called()

    @patch("serp_monitor.direct_api.urlopen")
    def test_update_campaign_name_sends_campaigns_update_and_returns_verified_result(self, mocked):
        mocked.return_value = _FakeResponse(
            {"result": {"UpdateResults": [{"Id": 123, "Warnings": [], "Errors": []}]}}
        )
        result = self.client.update_campaign_name(123, "New campaign name", confirmed=True)
        self.assertEqual(result["Id"], 123)
        request = mocked.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["method"], "update")
        self.assertEqual(
            payload["params"]["Campaigns"],
            [{"Id": 123, "Name": "New campaign name"}],
        )

    @patch("serp_monitor.direct_api.urlopen")
    def test_update_campaign_name_reports_object_level_errors(self, mocked):
        mocked.return_value = _FakeResponse(
            {"result": {"UpdateResults": [{"Id": 123, "Errors": [{"Message": "Invalid name"}]}]}}
        )
        with self.assertRaises(YandexDirectAPIError) as caught:
            self.client.update_campaign_name(123, "Bad name", confirmed=True)
        self.assertIn("Invalid name", str(caught.exception))

    @patch("serp_monitor.direct_api.urlopen")
    def test_update_campaign_name_reads_errors_when_yandex_omits_id(self, mocked):
        # The API documentation says ActionResult.Id is returned only when
        # there are no errors, so rejected operations may have Errors but no Id.
        mocked.return_value = _FakeResponse(
            {
                "result": {
                    "UpdateResults": [
                        {
                            "Errors": [
                                {
                                    "Code": 8800,
                                    "Message": "Campaign cannot be changed",
                                    "Details": "The campaign is archived",
                                }
                            ]
                        }
                    ]
                }
            }
        )
        with self.assertRaises(YandexDirectAPIError) as caught:
            self.client.update_campaign_name(123, "New name", confirmed=True)
        self.assertIn("Campaign cannot be changed", str(caught.exception))
        self.assertIn("8800", str(caught.exception))
        self.assertIn("The campaign is archived", str(caught.exception))
        self.assertEqual(caught.exception.api_code, 8800)

    def test_update_campaign_name_validates_id_and_name_before_network_call(self):
        with self.assertRaises(ValueError):
            self.client.update_campaign_name("12x", "Name", confirmed=True)
        with self.assertRaises(ValueError):
            self.client.update_campaign_name(123, "   ", confirmed=True)
        with self.assertRaises(ValueError):
            self.client.update_campaign_name(123, "x" * 256, confirmed=True)


if __name__ == "__main__":
    unittest.main()
