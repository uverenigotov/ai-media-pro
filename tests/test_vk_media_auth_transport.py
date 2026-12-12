from __future__ import annotations

import json
import unittest
from urllib.parse import parse_qs

from social_connector.vk_media import _api_call


class _Response:
    def __init__(self, payload: dict):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class VkMediaAuthTransportTests(unittest.TestCase):
    def test_retries_code_5_once_with_access_token_form_parameter(self):
        token = "vk-test-token"
        requests = []
        replies = iter([
            {"error": {"error_code": 5, "error_msg": "auth failed"}},
            {"response": {"upload_url": "https://upload.example.test/"}},
        ])

        def opener(request, timeout):
            requests.append(request)
            return _Response(next(replies))

        result = _api_call(
            "photos.getWallUploadServer",
            {"group_id": "123"},
            token=token,
            opener=opener,
        )

        self.assertEqual(result["upload_url"], "https://upload.example.test/")
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0].get_header("Authorization"), f"Bearer {token}")
        self.assertIsNone(requests[1].get_header("Authorization"))
        body = parse_qs(requests[1].data.decode("utf-8"))
        self.assertEqual(body["access_token"], [token])
        self.assertEqual(body["group_id"], ["123"])

    def test_does_not_retry_non_auth_errors(self):
        requests = []

        def opener(request, timeout):
            requests.append(request)
            return _Response({"error": {"error_code": 15, "error_msg": "access denied"}})

        with self.assertRaisesRegex(Exception, "VK отклонил (доступ|метод)"):
            _api_call(
                "photos.getWallUploadServer",
                {"group_id": "123"},
                token="vk-test-token",
                opener=opener,
            )

        self.assertEqual(len(requests), 1)


if __name__ == "__main__":
    unittest.main()
