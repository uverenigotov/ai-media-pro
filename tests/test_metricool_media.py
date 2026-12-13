"""Offline tests for safe, temporary Yandex Disk media links."""
import unittest
from unittest.mock import patch

from publishing.media_store import (
    REMOTE_PREFIX,
    BridgeRequestError,
    StorageAdapterError,
    YandexDiskBridge,
    get_temporary_download_url,
)


class TemporaryYandexLinkTests(unittest.TestCase):
    def test_returns_signed_https_yandex_download_url(self):
        signed = "https://downloader.disk.yandex.ru/disk/opaque-token?filename=image.jpg"
        with patch("publishing.media_store._bridge_request", return_value={"download_url": signed}) as bridge:
            self.assertEqual(YandexDiskBridge().get_temporary_download_url("image.jpg"), signed)
        bridge.assert_called_once_with({"action": "download_link", "path": "image.jpg"})

    def test_rejects_inline_small_file_without_temporary_url(self):
        with patch(
            "publishing.media_store._bridge_request",
            side_effect=[
                BridgeRequestError("Unknown action"),
                {"inline": True, "content_base64": "aGVsbG8="},
            ],
        ) as bridge:
            with self.assertRaisesRegex(StorageAdapterError, "равен 3 МиБ"):
                YandexDiskBridge().get_temporary_download_url("small.jpg")
        self.assertEqual(
            [call.args[0]["action"] for call in bridge.call_args_list],
            ["download_link", "get"],
        )

    def test_rejects_non_yandex_download_host(self):
        with patch(
            "publishing.media_store._bridge_request",
            return_value={"download_url": "https://example.com/image.jpg"},
        ):
            with self.assertRaises(StorageAdapterError):
                YandexDiskBridge().get_temporary_download_url("image.jpg")

    def test_rejects_path_traversal(self):
        with self.assertRaises(StorageAdapterError):
            YandexDiskBridge().get_temporary_download_url("../private.jpg")

    def test_local_media_is_never_exposed(self):
        with self.assertRaises(StorageAdapterError):
            get_temporary_download_url("local-image.jpg")

    def test_remote_media_uses_the_dedicated_download_link_action(self):
        signed = "https://downloader.disk.yandex.ru/disk/opaque-token"
        with patch("publishing.media_store._bridge_request", return_value={"download_url": signed}) as bridge:
            result = get_temporary_download_url(REMOTE_PREFIX + "publishing_abcd.jpg")
        self.assertEqual(result, signed)
        bridge.assert_called_once_with({"action": "download_link", "path": "publishing_abcd.jpg"})

    def test_legacy_bridge_falls_back_to_get_for_large_files(self):
        signed = "https://downloader.disk.yandex.ru/disk/opaque-token"
        with patch(
            "publishing.media_store._bridge_request",
            side_effect=[BridgeRequestError("Unknown action"), {"download_url": signed}],
        ) as bridge:
            result = get_temporary_download_url(REMOTE_PREFIX + "publishing_abcd.jpg")
        self.assertEqual(result, signed)
        self.assertEqual(
            [call.args[0]["action"] for call in bridge.call_args_list],
            ["download_link", "get"],
        )


if __name__ == "__main__":
    unittest.main()
