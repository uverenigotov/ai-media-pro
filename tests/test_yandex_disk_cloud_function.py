"""Contract tests for the deployable Yandex Cloud Disk Bridge source."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch


BRIDGE_PATH = Path(__file__).resolve().parents[1] / "cloud_functions" / "yandex_disk_bridge" / "index.py"
SPEC = importlib.util.spec_from_file_location("aimp_yandex_disk_cloud_function", BRIDGE_PATH)
bridge = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(bridge)


class YandexDiskCloudFunctionTests(unittest.TestCase):
    def invoke(self, action, payload=None):
        data = {"action": action, **(payload or {})}
        event = {
            "httpMethod": "POST",
            "headers": {"X-API-Key": "bridge-test-key"},
            "body": json.dumps(data),
        }
        response = bridge.handler(event, None)
        return response["statusCode"], json.loads(response["body"])

    def setUp(self):
        self.env = patch.dict(os.environ, {
            "YANDEX_DISK_TOKEN": "disk-test-token",
            "BRIDGE_API_KEY": "bridge-test-key",
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_yandex_http_error_is_logged_and_returned_with_safe_diagnostics(self):
        upstream = {
            "error": "DiskNotFoundError",
            "message": "Folder not found at https://disk.yandex.net/private?token=secret",
            "description": "OAuth hidden-secret",
        }
        error = urllib.error.HTTPError(
            "https://cloud-api.yandex.net/v1/disk/resources",
            404,
            "Not Found",
            {},
            io.BytesIO(json.dumps(upstream).encode("utf-8")),
        )
        with patch.object(bridge, "disk_request", side_effect=error), patch(
            "builtins.print"
        ) as log:
            status, body = self.invoke("list", {"path": ""})

        self.assertEqual(status, 502)
        self.assertEqual(body["upstream_status"], 404)
        self.assertEqual(body["stage"], "list")
        self.assertTrue(body["diagnostic_id"])
        self.assertIn("DiskNotFoundError", body["upstream_error"])
        self.assertNotIn("token=secret", body["upstream_error"])
        self.assertNotIn("hidden-secret", body["upstream_error"])
        logged = " ".join(str(call.args[0]) for call in log.call_args_list)
        self.assertIn("yandex_disk_bridge_error", logged)
        self.assertIn(body["diagnostic_id"], logged)
        self.assertNotIn("disk-test-token", logged)
        self.assertNotIn("bridge-test-key", logged)
        self.assertNotIn("token=secret", logged)


    def test_get_metadata_normalizes_full_disk_uri_without_duplicating_folder(self):
        calls = []

        def disk_request(url, token):
            calls.append(url)
            if "resources/download?" in url:
                return json.dumps({
                    "href": "https://downloader.disk.yandex.ru/signed-file",
                }).encode()
            return json.dumps({
                "type": "file",
                "mime_type": "video/mp4",
                "size": bridge.MAX_INLINE_SIZE + 1,
                "modified": "2026-12-18T00:00:00Z",
            }).encode()

        with patch.object(bridge, "disk_request", side_effect=disk_request):
            status, body = self.invoke("get", {
                "path": "disk:/Скрины/Проекты/клип.mp4",
            })

        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["filename"], "клип.mp4")
        self.assertEqual(len(calls), 2)
        self.assertIn(
            "path=disk%3A%2F%D0%A1%D0%BA%D1%80%D0%B8%D0%BD%D1%8B%2F%D0%9F%D1%80%D0%BE%D0%B5%D0%BA%D1%82%D1%8B%2F%D0%BA%D0%BB%D0%B8%D0%BF.mp4",
            calls[0],
        )
        self.assertNotIn("Скрины/disk:", calls[0])

    def test_rejects_full_disk_uri_for_another_folder(self):
        with patch.object(bridge, "disk_request") as disk_request:
            status, body = self.invoke("get", {
                "path": "disk:/Другие документы/private.mp4",
            })
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])
        disk_request.assert_not_called()

    def test_upload_link_returns_only_a_yandex_signed_put_url(self):
        captured = []

        def disk_request(url, token):
            captured.append((url, token))
            return json.dumps({
                "href": "https://uploader.disk.yandex.net/signed-token",
                "method": "PUT",
            }).encode()

        with patch.object(bridge, "disk_request", side_effect=disk_request):
            status, body = self.invoke("upload_link", {
                "path": "publishing_test.png",
                "content_type": "image/png",
                "overwrite": False,
            })

        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["method"], "PUT")
        self.assertEqual(body["upload_url"], "https://uploader.disk.yandex.net/signed-token")
        self.assertIn("/upload?", captured[0][0])
        self.assertIn("disk%3A%2F%D0%A1%D0%BA%D1%80%D0%B8%D0%BD%D1%8B%2Fpublishing_test.png", captured[0][0])
        self.assertEqual(captured[0][1], "disk-test-token")

    def test_download_link_returns_signed_url_for_small_and_large_files(self):
        calls = []

        def disk_request(url, token):
            calls.append(url)
            if "resources/download?" not in url:
                return json.dumps({
                    "type": "file",
                    "mime_type": "image/png",
                    "size": 1024,
                    "modified": "2026-12-18T00:00:00Z",
                }).encode()
            return json.dumps({"href": "https://downloader.disk.yandex.ru/signed-file"}).encode()

        with patch.object(bridge, "disk_request", side_effect=disk_request):
            status, body = self.invoke("download_link", {"path": "small.png"})

        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertFalse(body["inline"])
        self.assertEqual(body["size"], 1024)
        self.assertEqual(body["download_url"], "https://downloader.disk.yandex.ru/signed-file")
        self.assertEqual(len(calls), 2)

    def test_upload_link_rejects_mime_extension_mismatch_before_yandex_call(self):
        with patch.object(bridge, "disk_request") as disk_request:
            status, body = self.invoke("upload_link", {
                "path": "wrong.png",
                "content_type": "image/jpeg",
            })
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])
        disk_request.assert_not_called()

    def test_upload_link_rejects_untrusted_signed_host(self):
        with patch.object(
            bridge,
            "disk_request",
            return_value=json.dumps({
                "href": "https://attacker.example/upload",
                "method": "PUT",
            }).encode(),
        ):
            status, body = self.invoke("upload_link", {
                "path": "publishing_test.png",
                "content_type": "image/png",
            })
        self.assertEqual(status, 502)
        self.assertFalse(body["ok"])

    def test_download_link_rejects_untrusted_signed_host(self):
        def disk_request(url, token):
            if "resources/download?" not in url:
                return json.dumps({
                    "type": "file", "mime_type": "image/png", "size": 1024,
                }).encode()
            return json.dumps({"href": "https://attacker.example/file"}).encode()

        with patch.object(bridge, "disk_request", side_effect=disk_request):
            status, body = self.invoke("download_link", {"path": "small.png"})
        self.assertEqual(status, 502)
        self.assertFalse(body["ok"])

    def test_upload_link_rejects_path_traversal(self):
        with patch.object(bridge, "disk_request") as disk_request:
            status, body = self.invoke("upload_link", {
                "path": "../outside.png",
                "content_type": "image/png",
            })
        self.assertEqual(status, 400)
        disk_request.assert_not_called()

    def test_direct_cloud_function_event_shape_remains_supported(self):
        def disk_request(url, token):
            self.assertEqual(token, "disk-test-token")
            return json.dumps({
                "_embedded": {"items": [], "total": 0},
            }).encode()

        event = {
            "httpMethod": "POST",
            "api_key": "bridge-test-key",
            "action": "list",
            "path": "",
            "limit": 10,
            "offset": 0,
        }
        with patch.object(bridge, "disk_request", side_effect=disk_request):
            response = bridge.handler(event, None)
        self.assertEqual(response["statusCode"], 200)
        self.assertTrue(json.loads(response["body"])["ok"])

    def test_bridge_requires_its_own_api_key(self):
        event = {
            "httpMethod": "POST",
            "headers": {},
            "body": json.dumps({"action": "list"}),
        }
        response = bridge.handler(event, None)
        self.assertEqual(response["statusCode"], 403)
        self.assertFalse(json.loads(response["body"])["ok"])


if __name__ == "__main__":
    unittest.main()
