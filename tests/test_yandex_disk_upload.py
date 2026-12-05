"""Unit tests for direct Yandex Disk uploads (no network calls)."""
import unittest
from unittest.mock import patch

from yandex_disk_upload import upload_file_to_yandex_disk
from yandex_disk_bridge import YandexDiskBridgeError


class FakeResponse:
    def __init__(self, status=201):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class YandexDiskUploadTests(unittest.TestCase):
    @patch("yandex_disk_upload.urllib.request.urlopen")
    @patch("yandex_disk_upload._post_bridge")
    def test_requests_signed_link_then_puts_bytes_without_api_key(self, post_bridge, urlopen):
        post_bridge.return_value = {
            "ok": True,
            "action": "upload_link",
            "path": "Кампания/обложка.png",
            "content_type": "image/png",
            "method": "PUT",
            "upload_url": "https://uploader.disk.yandex.net/signed-token",
            "overwrite": False,
        }
        urlopen.return_value = FakeResponse(201)

        result = upload_file_to_yandex_disk(
            b"png-data", "Кампания/обложка.png",
            content_type="image/png", api_key="private-key",
            bridge_url="https://bridge.example.test",
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["path"], "Кампания/обложка.png")
        self.assertEqual(result["upload_status"], 201)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_method(), "PUT")
        self.assertEqual(request.data, b"png-data")
        self.assertEqual(request.get_header("Content-type"), "image/png")
        self.assertIsNone(request.get_header("X-api-key"))
        bridge_payload = post_bridge.call_args.args[0]
        self.assertEqual(bridge_payload["action"], "upload_link")
        self.assertFalse(bridge_payload["overwrite"])

    @patch("yandex_disk_upload._post_bridge")
    def test_rejects_mismatched_path_from_bridge(self, post_bridge):
        post_bridge.return_value = {
            "ok": True, "method": "PUT", "path": "other.png",
            "upload_url": "https://uploader.disk.yandex.net/signed",
        }
        with self.assertRaises(YandexDiskBridgeError):
            upload_file_to_yandex_disk(
                b"png", "image.png", content_type="image/png",
                api_key="key", bridge_url="https://bridge.example.test",
            )

    def test_rejects_invalid_path_and_mime(self):
        with self.assertRaises(ValueError):
            upload_file_to_yandex_disk(
                b"x", "../escape.png", content_type="image/png",
                api_key="key", bridge_url="https://bridge.example.test",
            )
        with self.assertRaises(ValueError):
            upload_file_to_yandex_disk(
                b"x", "payload.exe", content_type="application/octet-stream",
                api_key="key", bridge_url="https://bridge.example.test",
            )
        with self.assertRaises(ValueError):
            upload_file_to_yandex_disk(
                b"x", "wrong.png", content_type="application/pdf",
                api_key="key", bridge_url="https://bridge.example.test",
            )

    @patch("yandex_disk_upload.urllib.request.urlopen")
    @patch("yandex_disk_upload._post_bridge")
    def test_refuses_to_overwrite_by_default_on_conflict(self, post_bridge, urlopen):
        post_bridge.return_value = {
            "ok": True, "method": "PUT", "path": "image.png",
            "upload_url": "https://uploader.disk.yandex.net/signed",
        }
        from urllib.error import HTTPError
        urlopen.side_effect = HTTPError("https://uploader.disk.yandex.net/signed", 409, "Conflict", {}, None)
        with self.assertRaisesRegex(YandexDiskBridgeError, "уже существует"):
            upload_file_to_yandex_disk(
                b"png", "image.png", content_type="image/png",
                api_key="key", bridge_url="https://bridge.example.test",
            )


if __name__ == "__main__":
    unittest.main()

    @patch("yandex_disk_upload._post_bridge")
    def test_rejects_non_yandex_signed_upload_host(self, post_bridge):
        post_bridge.return_value = {
            "ok": True, "method": "PUT", "path": "image.png",
            "upload_url": "https://attacker.example.test/signed",
        }
        with self.assertRaisesRegex(YandexDiskBridgeError, "безопасную временную ссылку"):
            upload_file_to_yandex_disk(
                b"png", "image.png", content_type="image/png",
                api_key="key", bridge_url="https://bridge.example.test",
            )
