from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from cloud_functions.yandex_disk_bridge import index


class YandexDiskBridgeContractTests(unittest.TestCase):
    def setUp(self):
        self.previous = {key: os.environ.get(key) for key in ("YANDEX_DISK_TOKEN", "BRIDGE_API_KEY")}
        os.environ["YANDEX_DISK_TOKEN"] = "test-yandex-token"
        os.environ["BRIDGE_API_KEY"] = "test-bridge-key"

    def tearDown(self):
        for key, value in self.previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _event(self, payload):
        return {
            "httpMethod": "POST",
            "headers": {"X-API-Key": "test-bridge-key"},
            "body": json.dumps(payload),
        }

    @staticmethod
    def _body(response):
        return json.loads(response["body"])

    def test_download_link_returns_signed_url_for_small_image_without_inline_base64(self):
        metadata = {"type": "file", "mime_type": "image/jpeg", "size": 2048}
        signed = "https://downloader.disk.yandex.ru/disk/signed-example"
        with patch.object(index, "disk_request", return_value=json.dumps(metadata).encode()) as disk, patch.object(
            index, "get_download_link", return_value=signed
        ):
            response = index.handler(self._event({"action": "download_link", "path": "photo.jpg"}), None)
        body = self._body(response)
        self.assertEqual(response["statusCode"], 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["download_url"], signed)
        self.assertFalse(body["inline"])
        self.assertNotIn("content_base64", body)
        self.assertIn("photo.jpg", disk.call_args.args[0])
        self.assertIn("disk%3A%2F", disk.call_args.args[0])

    def test_upload_link_returns_yandex_signed_put_url(self):
        signed = "https://uploader.disk.yandex.net/upload/signed-example"
        with patch.object(index, "disk_request", return_value=json.dumps({
            "href": signed, "method": "PUT"
        }).encode()) as disk:
            response = index.handler(self._event({
                "action": "upload_link", "path": "publishing_photo.jpg",
                "content_type": "image/jpeg", "overwrite": False,
            }), None)
        body = self._body(response)
        self.assertEqual(response["statusCode"], 200)
        self.assertEqual(body["method"], "PUT")
        self.assertEqual(body["upload_url"], signed)
        self.assertIn("/upload?", disk.call_args.args[0])
        self.assertIn("overwrite=false", disk.call_args.args[0])

    def test_upload_link_rejects_mime_extension_mismatch(self):
        with patch.object(index, "disk_request") as disk:
            response = index.handler(self._event({
                "action": "upload_link", "path": "photo.png", "content_type": "image/jpeg",
            }), None)
        self.assertEqual(response["statusCode"], 400)
        disk.assert_not_called()

    def test_download_link_rejects_path_traversal(self):
        with patch.object(index, "disk_request") as disk:
            response = index.handler(self._event({
                "action": "download_link", "path": "../outside.jpg",
            }), None)
        self.assertEqual(response["statusCode"], 400)
        disk.assert_not_called()

    def test_upload_link_rejects_non_yandex_signed_url(self):
        with patch.object(index, "disk_request", return_value=json.dumps({
            "href": "https://example.com/not-yandex", "method": "PUT",
        }).encode()):
            response = index.handler(self._event({
                "action": "upload_link", "path": "photo.jpg", "content_type": "image/jpeg",
            }), None)
        self.assertEqual(response["statusCode"], 502)
        self.assertFalse(self._body(response)["ok"])


if __name__ == "__main__":
    unittest.main()
