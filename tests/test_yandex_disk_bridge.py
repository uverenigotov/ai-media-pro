"""Unit tests for the Yandex Disk bridge client (no network calls)."""
import base64
import json
import unittest
from unittest.mock import patch

from yandex_disk_bridge import (
    YandexDiskBridgeError,
    get_file_from_yandex_disk,
    get_image_from_yandex_disk,
    list_yandex_disk_files,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"test-image-bytes"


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


def response(payload):
    envelope = {"statusCode": 200, "body": json.dumps(payload, ensure_ascii=False)}
    return FakeResponse(json.dumps(envelope).encode("utf-8"))


class YandexDiskBridgeTests(unittest.TestCase):
    @patch("urllib.request.urlopen")
    def test_lists_files_in_screens_folder(self, urlopen):
        urlopen.return_value = response({
            "ok": True, "folder": "Скрины", "total": 2, "offset": 0,
            "limit": 100, "has_more": False,
            "files": [
                {"name": "верх.png", "size": len(PNG), "type": "image/png"},
                {"name": "таблица.xls", "size": 2048, "type": "application/vnd.ms-excel"},
            ],
        })
        result = list_yandex_disk_files(api_key="test-key")
        self.assertEqual(result["folder"], "Скрины")
        self.assertEqual([x["name"] for x in result["files"]], ["верх.png", "таблица.xls"])
        self.assertTrue(result["files"][1]["supported"])
        request = urlopen.call_args.args[0]
        self.assertEqual(json.loads(request.data), {"action": "list", "path": "", "offset": 0, "limit": 100})
        self.assertEqual(request.get_header("X-api-key"), "test-key")

    @patch("urllib.request.urlopen")
    def test_downloads_inline_image_and_keeps_legacy_wrapper(self, urlopen):
        payload = {"ok": True, "filename": "верх.png", "content_type": "image/png",
                   "size": len(PNG), "inline": True,
                   "content_base64": base64.b64encode(PNG).decode("ascii")}
        urlopen.return_value = response(payload)
        data, mime, filename = get_image_from_yandex_disk("верх.png", api_key="test-key")
        self.assertEqual((data, mime, filename), (PNG, "image/png", "верх.png"))

    @patch("urllib.request.urlopen")
    def test_downloads_inline_xls_file(self, urlopen):
        spreadsheet = b"legacy-xls-test-content"
        payload = {"ok": True, "filename": "отчёт.xls",
                   "content_type": "application/vnd.ms-excel",
                   "size": len(spreadsheet), "inline": True,
                   "content_base64": base64.b64encode(spreadsheet).decode("ascii")}
        urlopen.return_value = response(payload)
        data, metadata = get_file_from_yandex_disk("отчёт.xls", api_key="test-key")
        self.assertEqual(data, spreadsheet)
        self.assertEqual(metadata["content_type"], "application/vnd.ms-excel")

    @patch("urllib.request.urlopen")
    def test_downloads_large_file_using_temporary_https_url(self, urlopen):
        workbook = b"xlsx-binary-content"
        payload = {"ok": True, "filename": "таблица.xlsx",
                   "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                   "size": len(workbook), "inline": False,
                   "download_url": "https://downloader.disk.yandex.ru/signed-file"}
        urlopen.side_effect = [response(payload), FakeResponse(workbook)]
        data, metadata = get_file_from_yandex_disk("таблица.xlsx", api_key="test-key")
        self.assertEqual(data, workbook)
        self.assertEqual(metadata["filename"], "таблица.xlsx")
        self.assertEqual(urlopen.call_count, 2)

    @patch("urllib.request.urlopen")
    def test_rejects_non_yandex_download_url(self, urlopen):
        payload = {
            "ok": True, "filename": "image.png", "content_type": "image/png",
            "size": len(PNG), "inline": False,
            "download_url": "https://attacker.example/file",
        }
        urlopen.return_value = response(payload)
        with self.assertRaisesRegex(YandexDiskBridgeError, "безопасную"):
            get_file_from_yandex_disk("image.png", api_key="test-key")
        urlopen.assert_called_once()

    @patch("urllib.request.urlopen")
    def test_rejects_unsupported_mime(self, urlopen):
        urlopen.return_value = response({"ok": True, "filename": "unknown.bin",
                                         "content_type": "application/octet-stream",
                                         "size": 2, "inline": True,
                                         "content_base64": base64.b64encode(b"xx").decode("ascii")})
        with self.assertRaises(YandexDiskBridgeError):
            get_file_from_yandex_disk("unknown.bin", api_key="test-key")

    def test_rejects_path_in_filename(self):
        with self.assertRaises(ValueError):
            get_file_from_yandex_disk("../secret.xml", api_key="test-key")

    def test_rejects_invalid_pagination(self):
        with self.assertRaises(ValueError):
            list_yandex_disk_files(api_key="test-key", offset=-1)


    @patch("urllib.request.urlopen")
    def test_lists_nested_folder_and_returns_relative_paths(self, urlopen):
        urlopen.return_value = response({
            "ok": True, "folder": "Скрины", "path": "Проекты/2026",
            "total": 2, "offset": 0, "limit": 100, "has_more": False,
            "folders": [{"name": "Архив", "path": "Проекты/2026/Архив"}],
            "files": [{"name": "смета.xlsx", "path": "Проекты/2026/смета.xlsx",
                       "size": 512, "type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}],
        })
        result = list_yandex_disk_files(api_key="test-key", path="Проекты/2026")
        self.assertEqual(result["path"], "Проекты/2026")
        self.assertEqual(result["folders"][0]["path"], "Проекты/2026/Архив")
        self.assertEqual(result["files"][0]["path"], "Проекты/2026/смета.xlsx")
        request = urlopen.call_args.args[0]
        self.assertEqual(json.loads(request.data)["path"], "Проекты/2026")

    def test_rejects_parent_directory_navigation(self):
        with self.assertRaises(ValueError):
            list_yandex_disk_files(api_key="test-key", path="../outside")


if __name__ == "__main__":
    unittest.main()
