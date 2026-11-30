"""Unit tests for the Yandex Disk bridge client (no network calls)."""
import base64
import json
import unittest
from unittest.mock import patch

from yandex_disk_bridge import get_image_from_yandex_disk, YandexDiskBridgeError


PNG = b"\x89PNG\r\n\x1a\n" + b"test-image-bytes"
RESPONSE = {
    "ok": True,
    "filename": "верх.png",
    "content_type": "image/png",
    "size": len(PNG),
    "inline": True,
    "content_base64": base64.b64encode(PNG).decode("ascii"),
}


class FakeResponse:
    status = 200

    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, _limit=-1):
        return self.data


class YandexDiskBridgeTests(unittest.TestCase):
    @patch("urllib.request.urlopen")
    def test_reads_yandex_function_http_envelope(self, urlopen):
        envelope = {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps(RESPONSE, ensure_ascii=False),
        }
        urlopen.return_value = FakeResponse(json.dumps(envelope).encode("utf-8"))

        image, mime, filename = get_image_from_yandex_disk(
            "верх.png", api_key="test-key"
        )

        self.assertEqual(image, PNG)
        self.assertEqual(mime, "image/png")
        self.assertEqual(filename, "верх.png")
        request = urlopen.call_args.args[0]
        self.assertEqual(json.loads(request.data), {"action": "get", "filename": "верх.png"})
        self.assertEqual(request.get_header("X-api-key"), "test-key")

    @patch("urllib.request.urlopen")
    def test_rejects_non_image_payload(self, urlopen):
        bad = dict(RESPONSE, content_base64=base64.b64encode(b"not an image").decode("ascii"))
        urlopen.return_value = FakeResponse(json.dumps(bad).encode("utf-8"))
        with self.assertRaises(YandexDiskBridgeError):
            get_image_from_yandex_disk("верх.png", api_key="test-key")

    def test_rejects_path_in_filename(self):
        with self.assertRaises(ValueError):
            get_image_from_yandex_disk("../secret.png", api_key="test-key")


if __name__ == "__main__":
    unittest.main()
