from __future__ import annotations

import json
import unittest
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import parse_qs

from social_connector.vk_media import _api_call, _multipart_upload
from social_connector.vk import VkAdapterError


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


    def test_http_403_from_media_api_is_actionable_and_does_not_retry(self):
        calls = []

        def opener(request, timeout):
            calls.append(request)
            body = json.dumps({"error": {"error_code": 15, "error_msg": "access denied"}}).encode()
            raise HTTPError(request.full_url, 403, "Forbidden", {}, BytesIO(body))

        with self.assertRaisesRegex(VkAdapterError, "доступ пользовательского токена|недостаточно прав") as caught:
            _api_call(
                "photos.getWallUploadServer",
                {"group_id": "123"},
                token="private-vk-token",
                opener=opener,
            )
        self.assertEqual(len(calls), 1)
        self.assertNotIn("private-vk-token", str(caught.exception))

    def test_http_error_from_multipart_upload_reports_status_without_url(self):
        upload_url = "https://upload.example.test/private-upload-key"

        def opener(request, timeout):
            raise HTTPError(request.full_url, 413, "Payload Too Large", {}, BytesIO(b""))

        with self.assertRaisesRegex(VkAdapterError, "HTTP 413") as caught:
            _multipart_upload(
                upload_url,
                field_name="photo",
                filename="cover.jpg",
                media_bytes=b"image",
                mime_type="image/jpeg",
                opener=opener,
            )
        self.assertNotIn("private-upload-key", str(caught.exception))
