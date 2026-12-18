from __future__ import annotations

import base64
import hashlib
import json
import os
import tempfile
import urllib.error
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from publishing.media_store import (
    BridgeRequestError,
    StorageAdapterError,
    UploadConfirmationTimeout,
    YandexDiskBridge,
    _bridge_request,
    _put_signed_url,
    check_connection,
    materialize_media,
    resolve_media_path,
    save_upload,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"test-image-payload"


class FakeResponse:
    def __init__(self, status=201):
        self.status = status

    def read(self, size=-1):
        return b""

    def close(self):
        pass


class FakeHTTPSConnection:
    instances = []

    def __init__(self, host, port, timeout):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.headers = {}
        self.sent = bytearray()
        self.request_target = None
        self.__class__.instances.append(self)

    def putrequest(self, method, target):
        self.method = method
        self.request_target = target

    def putheader(self, name, value):
        self.headers[name.lower()] = value

    def endheaders(self):
        pass

    def send(self, data):
        self.sent.extend(data)

    def getresponse(self):
        return FakeResponse(201)

    def close(self):
        pass


class PublishingStorageAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.previous = {
            key: os.environ.get(key)
            for key in ("PUBLISHING_STORAGE_PROVIDER", "PUBLISHING_YANDEX_BRIDGE_API_KEY")
        }
        os.environ.pop("PUBLISHING_STORAGE_PROVIDER", None)
        os.environ.pop("PUBLISHING_YANDEX_BRIDGE_API_KEY", None)
        FakeHTTPSConnection.instances.clear()

    def tearDown(self):
        for key, value in self.previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.temp.cleanup()

    def _enable_remote(self):
        os.environ["PUBLISHING_STORAGE_PROVIDER"] = "yandex_disk"
        os.environ["PUBLISHING_YANDEX_BRIDGE_API_KEY"] = "test-key"

    def test_remote_path_normalizes_full_uri_for_configured_screens_folder(self):
        self.assertEqual(
            YandexDiskBridge._safe_remote_path("disk:/Скрины/Проекты/клип.mp4"),
            "Проекты/клип.mp4",
        )
        self.assertEqual(
            YandexDiskBridge._safe_remote_path("Проекты/клип.mp4"),
            "Проекты/клип.mp4",
        )
        self.assertEqual(
            YandexDiskBridge._safe_remote_path("Скрины/Проекты/клип.mp4"),
            "Проекты/клип.mp4",
        )
        with self.assertRaises(StorageAdapterError):
            YandexDiskBridge._safe_remote_path("disk:/Другие документы/private.mp4")

    def test_remote_file_info_uses_get_operation(self):
        os.environ["PUBLISHING_YANDEX_BRIDGE_API_KEY"] = "test-key"
        payload = {
            "ok": True,
            "filename": "LG 42 лайт меньше.mp4",
            "content_type": "video/mp4",
            "size": 12345,
            "modified": "2026-12-18T00:00:00Z",
            "inline": False,
            "download_url": "https://downloader.disk.yandex.ru/signed",
        }
        with patch("publishing.media_store._bridge_request", return_value=payload) as request:
            info = YandexDiskBridge().get_file_info("LG 42 лайт меньше.mp4")
        self.assertEqual(info["filename"], payload["filename"])
        self.assertEqual(info["content_type"], "video/mp4")
        self.assertEqual(info["size"], 12345)
        request.assert_called_once_with({
            "action": "get",
            "path": "LG 42 лайт меньше.mp4",
        })

    def test_remote_file_download_uses_get_operation(self):
        os.environ["PUBLISHING_YANDEX_BRIDGE_API_KEY"] = "test-key"
        payload = {
            "ok": True,
            "filename": "LG 42 лайт меньше.mp4",
            "content_type": "video/mp4",
            "size": len(PNG),
            "inline": False,
            "download_url": "https://downloader.disk.yandex.ru/signed",
        }
        target = self.root / "selected-video.mp4"
        with patch("publishing.media_store._bridge_request", return_value=payload) as request, patch(
            "publishing.media_store.urlopen", return_value=BytesIO(PNG)
        ):
            result = YandexDiskBridge().download_file(
                "LG 42 лайт меньше.mp4",
                target,
            )
        self.assertEqual(result.read_bytes(), PNG)
        request.assert_called_once_with({
            "action": "get",
            "path": "LG 42 лайт меньше.mp4",
        })

    def test_local_provider_remains_default_and_compatible(self):
        saved = save_upload(BytesIO(PNG), "cover.png", self.root)
        self.assertEqual(saved["storage_provider"], "local")
        self.assertEqual(resolve_media_path(self.root, saved["stored_name"]).read_bytes(), PNG)

    def test_bridge_http_error_exposes_safe_stage_and_upstream_diagnostics(self):
        self._enable_remote()
        payload = {
            "ok": False,
            "error": "Ошибка Яндекс Диска",
            "upstream_status": 404,
            "upstream_error": "DiskNotFoundError; Folder not found",
            "diagnostic_id": "abc123def456",
            "stage": "upload_link",
        }
        error = urllib.error.HTTPError(
            "https://functions.yandexcloud.net/bridge",
            502,
            "Bad Gateway",
            {},
            BytesIO(json.dumps(payload).encode("utf-8")),
        )
        with patch("publishing.media_store.urlopen", side_effect=error):
            with self.assertRaises(BridgeRequestError) as raised:
                _bridge_request({"action": "upload_link", "path": "publishing_test.png"})

        exc = raised.exception
        self.assertEqual(exc.http_status, 502)
        self.assertEqual(exc.upstream_status, 404)
        self.assertEqual(exc.diagnostic_id, "abc123def456")
        self.assertEqual(exc.stage, "upload_link")
        self.assertIn("DiskNotFoundError", str(exc))
        self.assertIn("ID диагностики: abc123def456", str(exc))


    def test_signed_put_streams_data_without_bridge_api_key(self):
        with patch("publishing.media_store.http.client.HTTPSConnection", FakeHTTPSConnection):
            status = _put_signed_url(
                "https://uploader.disk.yandex.net/signed/path?token=temporary",
                BytesIO(PNG),
                len(PNG),
                "image/png",
            )
        connection = FakeHTTPSConnection.instances[-1]
        self.assertEqual(status, 201)
        self.assertEqual(connection.method, "PUT")
        self.assertEqual(connection.sent, PNG)
        self.assertEqual(connection.headers["content-length"], str(len(PNG)))
        self.assertNotIn("x-api-key", connection.headers)

    def test_signed_put_reports_safe_diagnostics_without_signed_url(self):
        class BrokenConnection(FakeHTTPSConnection):
            def send(self, data):
                raise ConnectionResetError(104, "connection reset")

        with patch("publishing.media_store.http.client.HTTPSConnection", BrokenConnection):
            with self.assertRaises(StorageAdapterError) as raised:
                _put_signed_url(
                    "https://uploader.disk.yandex.net/signed/path?token=DO_NOT_EXPOSE",
                    BytesIO(PNG),
                    len(PNG),
                    "image/png",
                )
        message = str(raised.exception)
        self.assertIn("ConnectionResetError", message)
        self.assertIn("передано 0/", message)
        self.assertNotIn("DO_NOT_EXPOSE", message)
        self.assertNotIn("upload.example", message)

    def test_remote_upload_uses_upload_link_then_signed_put_and_verifies_metadata(self):
        self._enable_remote()
        captured = {}

        def bridge(payload, **kwargs):
            captured.setdefault("payloads", []).append(payload)
            if payload["action"] == "upload_link":
                return {"ok": True, "method": "PUT", "upload_url": "https://uploader.disk.yandex.net/signed"}
            if payload["action"] == "get":
                return {
                    "ok": True,
                    "filename": payload["path"],
                    "content_type": "image/png",
                    "size": len(PNG),
                    "inline": True,
                    "content_base64": base64.b64encode(PNG).decode(),
                }
            raise AssertionError(payload)

        def put(url, source, size, mime):
            captured["put"] = (url, source.read(), size, mime)
            return 201

        with patch("publishing.media_store._bridge_request", side_effect=bridge), patch(
            "publishing.media_store._put_signed_url", side_effect=put
        ):
            saved = save_upload(BytesIO(PNG), "cover.png", self.root)

        self.assertEqual(saved["storage_provider"], "yandex_disk")
        self.assertTrue(saved["stored_name"].startswith("yandex_disk:publishing_"))
        self.assertIsNone(saved["path"])
        self.assertEqual(saved["sha256"], hashlib.sha256(PNG).hexdigest())
        self.assertEqual(captured["put"][1], PNG)
        self.assertEqual(captured["put"][2:], (len(PNG), "image/png"))
        self.assertEqual(captured["payloads"][0]["action"], "upload_link")
        self.assertFalse(captured["payloads"][0]["overwrite"])

    def test_remote_upload_recovers_when_put_acknowledgement_times_out(self):
        self._enable_remote()
        calls = []

        def bridge(payload, **kwargs):
            calls.append(payload["action"])
            if payload["action"] == "upload_link":
                return {
                    "ok": True,
                    "method": "PUT",
                    "upload_url": "https://uploader.disk.yandex.net/signed",
                }
            if payload["action"] == "get":
                return {
                    "ok": True,
                    "filename": payload["path"],
                    "content_type": "image/png",
                    "size": len(PNG),
                    "inline": True,
                    "content_base64": base64.b64encode(PNG).decode(),
                }
            raise AssertionError(payload)

        def put(url, source, size, mime):
            raise UploadConfirmationTimeout(size, size)

        with patch("publishing.media_store._bridge_request", side_effect=bridge), patch(
            "publishing.media_store._put_signed_url", side_effect=put
        ):
            saved = save_upload(BytesIO(PNG), "cover.png", self.root)

        self.assertEqual(saved["storage_provider"], "yandex_disk")
        self.assertEqual(saved["sha256"], hashlib.sha256(PNG).hexdigest())
        # One get downloads and SHA-256 verifies the remote file; the second
        # confirms its metadata before the media record is returned.
        self.assertEqual(calls, ["upload_link", "get", "get"])

    def test_remote_upload_does_not_accept_unverified_copy_after_put_timeout(self):
        self._enable_remote()
        corrupt = b"\x89PNG\r\n\x1a\n" + b"corrupted-payload"

        def bridge(payload, **kwargs):
            if payload["action"] == "upload_link":
                return {
                    "ok": True,
                    "method": "PUT",
                    "upload_url": "https://uploader.disk.yandex.net/signed",
                }
            if payload["action"] == "get":
                return {
                    "ok": True,
                    "filename": payload["path"],
                    "content_type": "image/png",
                    "size": len(corrupt),
                    "inline": True,
                    "content_base64": base64.b64encode(corrupt).decode(),
                }
            raise AssertionError(payload)

        with patch("publishing.media_store._bridge_request", side_effect=bridge), patch(
            "publishing.media_store._put_signed_url",
            side_effect=UploadConfirmationTimeout(len(PNG), len(PNG)),
        ):
            with self.assertRaisesRegex(StorageAdapterError, "SHA-256"):
                save_upload(BytesIO(PNG), "cover.png", self.root)

    def test_remote_avi_upload_keeps_original_bytes_and_mime_type(self):
        self._enable_remote()
        avi_bytes = b"RIFF" + b"\x10\x00\x00\x00" + b"AVI " + b"avi-payload"
        captured = {}

        def bridge(payload, **kwargs):
            if payload["action"] == "upload_link":
                captured["path"] = payload["path"]
                captured["mime_type"] = payload["content_type"]
                return {
                    "ok": True,
                    "method": "PUT",
                    "upload_url": "https://uploader.disk.yandex.net/signed",
                }
            if payload["action"] == "get":
                return {
                    "ok": True,
                    "filename": payload["path"],
                    "content_type": "video/x-msvideo",
                    "size": len(avi_bytes),
                    "inline": True,
                    "content_base64": base64.b64encode(avi_bytes).decode(),
                }
            raise AssertionError(payload)

        def put(url, source, size, mime):
            captured["put"] = (url, source.read(), size, mime)
            return 201

        with patch("publishing.media_store._bridge_request", side_effect=bridge), patch(
            "publishing.media_store._put_signed_url", side_effect=put
        ):
            saved = save_upload(BytesIO(avi_bytes), "camera.avi", self.root)

        self.assertEqual(saved["mime_type"], "video/x-msvideo")
        self.assertTrue(saved["stored_name"].endswith(".avi"))
        self.assertEqual(saved["sha256"], hashlib.sha256(avi_bytes).hexdigest())
        self.assertEqual(captured["mime_type"], "video/x-msvideo")
        self.assertEqual(captured["put"][1], avi_bytes)
        self.assertEqual(captured["put"][2:], (len(avi_bytes), "video/x-msvideo"))

    def test_duplicate_remote_upload_is_reused_only_after_checksum_verification(self):
        self._enable_remote()
        calls = []

        def bridge(payload, **kwargs):
            calls.append(payload["action"])
            if payload["action"] == "upload_link":
                raise BridgeRequestError("conflict", http_status=502, upstream_status=409)
            return {
                "ok": True,
                "filename": payload["path"],
                "content_type": "image/png",
                "size": len(PNG),
                "inline": True,
                "content_base64": base64.b64encode(PNG).decode(),
            }

        with patch("publishing.media_store._bridge_request", side_effect=bridge):
            saved = save_upload(BytesIO(PNG), "cover.png", self.root)
        self.assertTrue(saved["stored_name"].startswith("yandex_disk:"))
        self.assertEqual(calls, ["upload_link", "get", "get"])

    def test_remote_download_checks_size_and_sha(self):
        os.environ["PUBLISHING_YANDEX_BRIDGE_API_KEY"] = "test-key"
        response = {
            "ok": True,
            "filename": "cover.png",
            "content_type": "image/png",
            "size": len(PNG),
            "inline": True,
            "content_base64": base64.b64encode(PNG).decode(),
        }
        target = self.root / "downloaded.png"
        with patch("publishing.media_store._bridge_request", return_value=response):
            result = YandexDiskBridge().download_file(
                "publishing_test.png",
                target,
                expected_sha256=hashlib.sha256(PNG).hexdigest(),
            )
        self.assertEqual(result.read_bytes(), PNG)

    def test_remote_download_http_error_exposes_status_without_signed_url(self):
        os.environ["PUBLISHING_YANDEX_BRIDGE_API_KEY"] = "test-key"
        response = {
            "ok": True,
            "size": len(PNG),
            "inline": False,
            "download_url": "https://downloader.disk.yandex.ru/signed?secret=DO_NOT_EXPOSE",
        }
        error = urllib.error.HTTPError(
            response["download_url"], 403, "Forbidden", {}, BytesIO(b"")
        )
        with patch("publishing.media_store._bridge_request", return_value=response), patch(
            "publishing.media_store.urlopen", side_effect=error
        ):
            with self.assertRaises(StorageAdapterError) as raised:
                YandexDiskBridge().download_file("file.png", self.root / "denied.png")
        message = str(raised.exception)
        self.assertIn("HTTP 403", message)
        self.assertNotIn("DO_NOT_EXPOSE", message)
        self.assertNotIn("downloader.disk.yandex.ru", message)

    def test_remote_download_rejects_bad_checksum(self):
        os.environ["PUBLISHING_YANDEX_BRIDGE_API_KEY"] = "test-key"
        response = {
            "ok": True,
            "size": len(PNG),
            "inline": True,
            "content_base64": base64.b64encode(PNG).decode(),
        }
        with patch("publishing.media_store._bridge_request", return_value=response):
            with self.assertRaisesRegex(StorageAdapterError, "Контрольная сумма"):
                YandexDiskBridge().download_file(
                    "file.png", self.root / "bad.png", expected_sha256="bad"
                )

    def test_remote_download_rejects_untrusted_signed_url(self):
        os.environ["PUBLISHING_YANDEX_BRIDGE_API_KEY"] = "test-key"
        response = {
            "ok": True,
            "size": len(PNG),
            "inline": False,
            "download_url": "https://attacker.example/file",
        }
        with patch("publishing.media_store._bridge_request", return_value=response), patch(
            "publishing.media_store.urlopen"
        ) as download:
            with self.assertRaisesRegex(StorageAdapterError, "небезопасную"):
                YandexDiskBridge().download_file("file.png", self.root / "unsafe.png")
        download.assert_not_called()

    def test_materialize_remote_file_downloads_to_temporary_local_path(self):
        media = {
            "stored_name": "yandex_disk:publishing_test.png",
            "original_name": "cover.png",
            "sha256": "abc",
        }

        def fake_download(remote_path, target, expected_sha256=None):
            Path(target).write_bytes(PNG)
            return Path(target)

        with patch.object(YandexDiskBridge, "download_file", side_effect=fake_download):
            with materialize_media(self.root, media) as path:
                self.assertEqual(path.read_bytes(), PNG)
                self.assertTrue(path.is_file())
            self.assertFalse(path.exists())

    def test_connection_check_preflights_list_download_and_upload_links_without_uploading(self):
        self._enable_remote()
        calls = []

        def bridge(payload, **kwargs):
            calls.append(payload)
            if payload["action"] == "list":
                return {
                    "ok": True, "folder": "Скрины", "total": 12,
                    "files": [{"name": "existing.png", "path": "existing.png", "type": "image/png"}],
                }
            if payload["action"] == "download_link":
                return {"ok": True, "download_url": "https://downloader.disk.yandex.ru/signed"}
            if payload["action"] == "upload_link":
                return {"ok": True, "method": "PUT", "upload_url": "https://uploader.disk.yandex.net/signed"}
            raise AssertionError(payload)

        with patch("publishing.media_store._bridge_request", side_effect=bridge), patch(
            "publishing.media_store._put_signed_url"
        ) as put:
            status = check_connection(self.root)

        self.assertEqual(status["provider"], "yandex_disk")
        self.assertEqual(status["total"], 12)
        self.assertTrue(status["list_checked"])
        self.assertTrue(status["download_link_checked"])
        self.assertTrue(status["upload_link_checked"])
        self.assertFalse(status["upload_bytes_sent"])
        self.assertEqual([item["action"] for item in calls], ["list", "download_link", "upload_link"])
        put.assert_not_called()

    def test_connection_check_reports_download_link_skipped_when_folder_has_no_media(self):
        self._enable_remote()

        def bridge(payload, **kwargs):
            if payload["action"] == "list":
                return {"ok": True, "folder": "Скрины", "total": 0, "files": []}
            if payload["action"] == "upload_link":
                return {"ok": True, "method": "PUT", "upload_url": "https://uploader.disk.yandex.net/signed"}
            raise AssertionError(payload)

        with patch("publishing.media_store._bridge_request", side_effect=bridge) as request:
            status = check_connection(self.root)

        self.assertFalse(status["download_link_checked"])
        self.assertTrue(status["upload_link_checked"])
        self.assertEqual([call.args[0]["action"] for call in request.call_args_list], ["list", "upload_link"])

    def test_signed_put_rejects_non_yandex_host_before_sending_bytes(self):
        with patch("publishing.media_store.http.client.HTTPSConnection") as connection:
            with self.assertRaisesRegex(StorageAdapterError, "небезопасную"):
                _put_signed_url(
                    "https://attacker.example/upload?token=secret",
                    BytesIO(PNG), len(PNG), "image/png",
                )
        connection.assert_not_called()

    def test_download_link_errors_are_not_hidden_by_legacy_get_fallback(self):
        os.environ["PUBLISHING_YANDEX_BRIDGE_API_KEY"] = "test-key"
        failure = BridgeRequestError("auth rejected", http_status=403)
        with patch("publishing.media_store._bridge_request", side_effect=failure) as request:
            with self.assertRaisesRegex(BridgeRequestError, "auth rejected"):
                YandexDiskBridge().get_temporary_download_url("existing.png")
        request.assert_called_once_with({"action": "download_link", "path": "existing.png"})

    def test_temporary_download_url_accepts_small_file_signed_link(self):
        os.environ["PUBLISHING_YANDEX_BRIDGE_API_KEY"] = "test-key"
        with patch(
            "publishing.media_store._bridge_request",
            return_value={"ok": True, "inline": False, "size": len(PNG),
                          "download_url": "https://downloader.disk.yandex.ru/signed"},
        ) as request:
            url = YandexDiskBridge().get_temporary_download_url("small.png")
        self.assertEqual(url, "https://downloader.disk.yandex.ru/signed")
        request.assert_called_once_with({"action": "download_link", "path": "small.png"})

    def test_local_traversal_protection_remains(self):
        with self.assertRaises(ValueError):
            resolve_media_path(self.root, "../outside.png")


    def test_large_remote_download_streams_from_temporary_signed_url(self):
        os.environ["PUBLISHING_YANDEX_BRIDGE_API_KEY"] = "test-key"
        payload = b"large-video-chunk-" * 180000
        response = {
            "ok": True,
            "filename": "video.mp4",
            "content_type": "video/mp4",
            "size": len(payload),
            "inline": False,
            "download_url": "https://downloader.disk.yandex.ru/temporary-signed-url",
        }
        target = self.root / "large-video.mp4"
        with patch("publishing.media_store._bridge_request", return_value=response), patch(
            "publishing.media_store.urlopen", return_value=BytesIO(payload)
        ) as download:
            result = YandexDiskBridge().download_file(
                "publishing_video.mp4",
                target,
                expected_sha256=hashlib.sha256(payload).hexdigest(),
            )
        self.assertEqual(result.stat().st_size, len(payload))
        self.assertEqual(hashlib.sha256(result.read_bytes()).hexdigest(), hashlib.sha256(payload).hexdigest())
        download.assert_called_once()


if __name__ == "__main__":
    unittest.main()
