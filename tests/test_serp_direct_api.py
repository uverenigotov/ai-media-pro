from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from serp_monitor.direct_api import (
    YandexDirectAPIError,
    YandexDirectClient,
    YandexDirectConfig,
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


if __name__ == "__main__":
    unittest.main()
