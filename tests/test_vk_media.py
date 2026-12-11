from __future__ import annotations

import json
import unittest
from io import BytesIO
from urllib.parse import parse_qs

from social_connector.vk_media import upload_vk_wall_photo, upload_vk_wall_video
from social_connector.vk import VkAdapterError


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class VkMediaUploadTests(unittest.TestCase):
    def test_photo_upload_uses_user_token_and_returns_community_attachment(self):
        calls = []

        def fake_open(request, timeout):
            calls.append(request)
            if "/method/photos.getWallUploadServer" in request.full_url:
                self.assertEqual(request.get_header("Authorization"), "Bearer user-media-token")
                return FakeResponse({"response": {"upload_url": "https://upload.vk.com/photo"}})
            if request.full_url == "https://upload.vk.com/photo":
                body = request.data
                self.assertIn(b"\\r\\n", body)
                self.assertNotIn(b"\\\\r\\n", body)
                self.assertTrue(body.startswith(b"------AIMediaPro"))
                self.assertIn(b'name="photo"; filename="cover.jpg"', body)
                self.assertIn(b"image/jpeg", body)
                return FakeResponse({"server": 11, "photo": "[{}]", "hash": "abc"})
            if "/method/photos.saveWallPhoto" in request.full_url:
                params = parse_qs(request.data.decode("utf-8"))
                self.assertEqual(params["group_id"], ["456"])
                self.assertEqual(params["server"], ["11"])
                return FakeResponse({"response": [{"owner_id": -456, "id": 789, "access_key": "key"}]})
            raise AssertionError(request.full_url)

        result = upload_vk_wall_photo(
            group_id="456",
            filename="cover.jpg",
            media_bytes=b"\xff\xd8\xffimage",
            mime_type="image/jpeg",
            user_token="user-media-token",
            opener=fake_open,
        )
        self.assertEqual(result["attachment"], "photo-456_789_key")
        self.assertEqual(len(calls), 3)

    def test_video_upload_requests_upload_url_then_sends_video_file(self):
        calls = []

        def fake_open(request, timeout):
            calls.append(request)
            if "/method/video.save" in request.full_url:
                self.assertEqual(request.get_header("Authorization"), "Bearer user-media-token")
                params = parse_qs(request.data.decode("utf-8"))
                self.assertEqual(params["group_id"], ["456"])
                self.assertEqual(params["wallpost"], ["0"])
                return FakeResponse({"response": {
                    "upload_url": "https://upload.vk.com/video",
                    "video_id": 321,
                    "owner_id": -456,
                    "access_key": "video-key",
                }})
            if request.full_url == "https://upload.vk.com/video":
                self.assertIn(b'name="video_file"; filename="clip.mp4"', request.data)
                self.assertIn(b"video/mp4", request.data)
                return FakeResponse({"size": 8})
            raise AssertionError(request.full_url)

        result = upload_vk_wall_video(
            group_id="456",
            filename="clip.mp4",
            media_bytes=b"\x00\x00\x00\x18ftypisom",
            mime_type="video/mp4",
            user_token="user-media-token",
            opener=fake_open,
        )
        self.assertEqual(result["attachment"], "video-456_321_video-key")
        self.assertEqual(len(calls), 2)

    def test_photo_upload_rejects_empty_or_non_image_file_before_api(self):
        calls = []

        def fake_open(request, timeout):
            calls.append(request)
            raise AssertionError("API must not be called")

        with self.assertRaisesRegex(VkAdapterError, "статичные"):
            upload_vk_wall_photo(
                group_id="456", filename="anim.gif", media_bytes=b"GIF89a",
                mime_type="image/gif", user_token="token", opener=fake_open,
            )
        self.assertEqual(calls, [])

    def test_video_upload_rejects_unsupported_mime(self):
        with self.assertRaisesRegex(VkAdapterError, "MP4, MOV или AVI"):
            upload_vk_wall_video(
                group_id="456", filename="animation.gif", media_bytes=b"GIF89a",
                mime_type="image/gif", user_token="token",
            )


if __name__ == "__main__":
    unittest.main()
