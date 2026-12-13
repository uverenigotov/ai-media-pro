"""Offline tests for safe, temporary Yandex Disk media links."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from publishing.media_store import (
    REMOTE_PREFIX,
    BridgeRequestError,
    StorageAdapterError,
    YandexDiskBridge,
    get_temporary_download_url,
    get_metricool_media_url,
    import_remote_media,
    list_yandex_disk_media_files,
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

    def test_local_computer_upload_is_mirrored_to_private_yandex_before_metricool(self):
        mp4 = b"\\x00\\x00\\x00\\x18ftypisom" + b"video-data"
        with tempfile.TemporaryDirectory() as temp_dir:
            media_path = Path(temp_dir) / "clip.mp4"
            media_path.write_bytes(mp4)
            media = {
                "stored_name": "local-clip.mp4",
                "original_name": "clip.mp4",
                "mime_type": "video/mp4",
                "size_bytes": len(mp4),
                "sha256": hashlib.sha256(mp4).hexdigest(),
            }
            bridge = Mock()
            bridge.upload_stream.return_value = {
                "stored_name": REMOTE_PREFIX + "publishing_clip.mp4"
            }
            bridge.get_temporary_download_url.return_value = (
                "https://downloader.disk.yandex.ru/disk/temporary"
            )
            with patch("publishing.media_store.YandexDiskBridge", return_value=bridge):
                url = get_metricool_media_url(temp_dir, media)
            self.assertEqual(url, "https://downloader.disk.yandex.ru/disk/temporary")
            bridge.upload_stream.assert_called_once()
            self.assertEqual(bridge.upload_stream.call_args.args[1], "clip.mp4")
            bridge.get_temporary_download_url.assert_called_once_with("publishing_clip.mp4")

    def test_remote_yandex_media_is_not_uploaded_again(self):
        bridge = Mock()
        bridge.get_temporary_download_url.return_value = (
            "https://downloader.disk.yandex.ru/disk/temporary"
        )
        media = {"stored_name": REMOTE_PREFIX + "existing.mp4"}
        with patch("publishing.media_store.YandexDiskBridge", return_value=bridge):
            url = get_metricool_media_url("unused", media)
        self.assertEqual(url, "https://downloader.disk.yandex.ru/disk/temporary")
        bridge.upload_stream.assert_not_called()
        bridge.get_temporary_download_url.assert_called_once_with("existing.mp4")

    def test_lists_yandex_disk_media_through_existing_bridge(self):
        files = [{"name": "clip.mp4", "path": "clip.mp4", "type": "video/mp4"}]
        bridge = Mock()
        bridge.list_files.return_value = {"files": files}
        with patch("publishing.media_store.YandexDiskBridge", return_value=bridge):
            self.assertEqual(list_yandex_disk_media_files(), files)

    def test_remote_media_import_register_payload_keeps_original_disk_path(self):
        mp4 = b"\\x00\\x00\\x00\\x18ftypisom" + b"video-data"
        bridge = Mock()
        bridge.get_file_info.return_value = {
            "content_type": "video/mp4",
            "size": len(mp4),
        }
        def write_download(_path, destination, expected_sha256=None):
            Path(destination).write_bytes(mp4)
            return Path(destination)
        bridge.download_file.side_effect = write_download
        with patch("publishing.media_store.YandexDiskBridge", return_value=bridge):
            with patch("publishing.media_store._secret_value", return_value=str(1024 * 1024)):
                media = import_remote_media("clips/clip.mp4")
        self.assertEqual(media["stored_name"], REMOTE_PREFIX + "clips/clip.mp4")
        self.assertEqual(media["mime_type"], "video/mp4")
        self.assertEqual(media["sha256"], hashlib.sha256(mp4).hexdigest())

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
