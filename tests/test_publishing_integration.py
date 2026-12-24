from __future__ import annotations

import json
import math
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path

# Use real Streamlit when installed so the AppTest smoke suite can run in
# the same unittest discovery pass. Keep a lightweight fallback for minimal
# environments that only run the storage/queue integration tests.
try:
    import streamlit  # noqa: F401
except ImportError:
    sys.modules.setdefault("streamlit", types.ModuleType("streamlit"))

from media_library import ensure_media_schema, get_media_asset, get_media_root, list_media_assets, read_media_asset, save_asset_bytes
from publishing.integrated_ui import (
    _asset_upload_name, _clean_text, _post_label, _today_in_timezone,
    _vk_media_scope_available, build_publication_preview, render_publication_preview,
    publish_vk_draft_job, publish_telegram_draft_job, publish_bulk_draft_job,
)
from publishing.media_store import resolve_media_path, save_upload
from publishing.queue import (claim_due_jobs, claim_draft_job_for_manual_delivery, get_delivery, initialize_queue, mark_failed)
from publishing.store import create_jobs, get_events, initialize, list_jobs, list_media, normalize_schedule, register_media

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"test-image-payload"


class PublishingIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = self.root / "publishing.sqlite3"
        self.media_dir = self.root / "publishing_media"
        initialize(self.db)
        initialize_queue(self.db)

    def tearDown(self):
        self.temp.cleanup()

    def test_publishing_default_hashtags_are_added_once(self):
        from publishing.store import ensure_publishing_hashtags

        expected = "#smm #контент #продвижение #армавиртелеремонт #ремонтlcdtv #ремонтledtv #вейбкодинг #parfiloff #уверениготов"
        self.assertEqual(ensure_publishing_hashtags("Текст"), "Текст\n\n" + expected)
        self.assertEqual(ensure_publishing_hashtags("Текст\n\n" + expected), "Текст\n\n" + expected)
        self.assertEqual(
            ensure_publishing_hashtags("Текст\n\n#smm #контент #тест"),
            "Текст\n\n#smm #контент #тест\n\n#продвижение #армавиртелеремонт #ремонтlcdtv #ремонтledtv #вейбкодинг #parfiloff #уверениготов",
        )

    def test_create_one_job_per_platform_and_keep_source_snapshot(self):
        job_ids = create_jobs(
            self.db,
            platforms=["telegram", "vk"],
            title="Заголовок на момент подготовки",
            caption="Текст и хэштеги",
            source_post_id="42",
            platform_payloads={
                "telegram": {"source_media_asset_id": "asset-1", "source_media_sha256": "abc"},
            },
        )
        self.assertEqual(len(job_ids), 2)
        jobs = {job["platform"]: job for job in list_jobs(self.db)}
        self.assertEqual(set(jobs), {"telegram", "vk"})
        self.assertEqual(jobs["telegram"]["source_post_id"], "42")
        self.assertEqual(jobs["telegram"]["title"], "Заголовок на момент подготовки")
        self.assertEqual(
            json.loads(jobs["telegram"]["platform_payload"])["source_media_asset_id"],
            "asset-1",
        )
        self.assertEqual(len(get_events(self.db, job_ids[0])), 1)

    def test_planned_jobs_enter_queue_once_and_expired_lease_requires_review(self):
        create_jobs(
            self.db,
            platforms=["telegram"],
            title="Тест расписания",
            status="planned",
            scheduled_at_utc="2026-01-01T10:00:00+00:00",
        )
        initialize_queue(self.db)
        initialize_queue(self.db)
        first_now = datetime(2026, 1, 2, 10, 0, tzinfo=timezone.utc)
        first_claim = claim_due_jobs(
            self.db, "worker-a", now=first_now, lease_seconds=10
        )
        self.assertEqual(len(first_claim), 1)
        self.assertEqual(first_claim[0]["attempts"], 1)

        second_claim = claim_due_jobs(
            self.db,
            "worker-b",
            now=first_now + timedelta(seconds=11),
            lease_seconds=10,
        )
        self.assertEqual(second_claim, [])
        delivery = get_delivery(self.db, first_claim[0]["job_id"])
        self.assertEqual(delivery["status"], "failed")
        self.assertEqual(delivery["last_error_code"], "WORKER_LEASE_EXPIRED")

    def test_schedule_timezone_conversion_and_dst_validation(self):
        normal = normalize_schedule(datetime(2026, 3, 29, 1, 30), "Europe/Berlin")
        self.assertEqual(normal, "2026-03-29T00:30:00+00:00")
        with self.assertRaisesRegex(ValueError, "не существует"):
            normalize_schedule(datetime(2026, 3, 29, 2, 30), "Europe/Berlin")
        with self.assertRaisesRegex(ValueError, "неоднозначно"):
            normalize_schedule(datetime(2026, 10, 25, 2, 30), "Europe/Berlin")
        with self.assertRaisesRegex(ValueError, "Неизвестный часовой пояс"):
            normalize_schedule(datetime(2026, 1, 1, 12, 0), "Not/A_Real_Zone")
        aware = normalize_schedule(
            datetime.fromisoformat("2026-01-01T15:00:00+03:00"),
            "Europe/Berlin",
        )
        self.assertEqual(aware, "2026-01-01T12:00:00+00:00")

    def test_private_media_signature_hash_and_safe_path(self):
        saved = save_upload(BytesIO(PNG_BYTES), "cover.png", self.media_dir)
        media_key = register_media(self.db, saved)
        self.assertTrue(media_key)
        path = resolve_media_path(self.media_dir, saved["stored_name"])
        self.assertEqual(path.read_bytes(), PNG_BYTES)
        self.assertEqual(saved["sha256"], __import__("hashlib").sha256(PNG_BYTES).hexdigest())
        with self.assertRaises(ValueError):
            resolve_media_path(self.media_dir, "../outside.png")
        with self.assertRaises(ValueError):
            save_upload(BytesIO(b"not-a-png"), "bad.png", self.media_dir)

    def test_duplicate_yandex_import_refreshes_stale_remote_path(self):
        first = {
            "media_key": "first-key",
            "original_name": "LG 42 лайт меньше.mp4",
            "stored_name": "yandex_disk:old-folder/LG 42 лайт меньше.mp4",
            "mime_type": "video/mp4",
            "size_bytes": 1234,
            "sha256": "same-video-sha256",
        }
        second = {
            **first,
            "media_key": "second-key",
            "stored_name": "yandex_disk:LG 42 лайт меньше.mp4",
        }
        self.assertEqual(register_media(self.db, first), "first-key")
        self.assertEqual(register_media(self.db, second), "first-key")
        stored = list_media(self.db)
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["media_key"], "first-key")
        self.assertEqual(stored[0]["stored_name"], second["stored_name"])
        self.assertEqual(stored[0]["original_name"], second["original_name"])
        self.assertEqual(stored[0]["size_bytes"], second["size_bytes"])

    def test_duplicate_remote_import_does_not_replace_local_canonical_media(self):
        local = {
            "media_key": "local-key",
            "original_name": "clip.mp4",
            "stored_name": "local-clip.mp4",
            "mime_type": "video/mp4",
            "size_bytes": 1234,
            "sha256": "same-local-video-sha256",
        }
        remote = {
            **local,
            "media_key": "remote-key",
            "stored_name": "yandex_disk:clip.mp4",
        }
        self.assertEqual(register_media(self.db, local), "local-key")
        self.assertEqual(register_media(self.db, remote), "local-key")
        stored = list_media(self.db)
        self.assertEqual(stored[0]["stored_name"], "local-clip.mp4")

    def test_private_media_store_accepts_gif_animation(self):
        gif_bytes = b"GIF89a" + b"gif-payload"
        saved = save_upload(BytesIO(gif_bytes), "gemini-animation.gif", self.media_dir)
        self.assertEqual(saved["mime_type"], "image/gif")
        self.assertEqual(saved["size_bytes"], len(gif_bytes))
        self.assertEqual(
            resolve_media_path(self.media_dir, saved["stored_name"]).read_bytes(),
            gif_bytes,
        )

    def test_private_media_store_accepts_mp4_video(self):
        video_bytes = b"\x00\x00\x00\x18ftypisom" + b"video-payload"
        saved = save_upload(BytesIO(video_bytes), "short-video.mp4", self.media_dir)
        self.assertEqual(saved["mime_type"], "video/mp4")
        self.assertEqual(saved["size_bytes"], len(video_bytes))
        self.assertEqual(
            resolve_media_path(self.media_dir, saved["stored_name"]).read_bytes(),
            video_bytes,
        )

    def test_private_media_store_preserves_mov_and_avi_original_bytes(self):
        mov_bytes = b"\x00\x00\x00\x18ftypqt  " + b"mov-payload"
        avi_bytes = b"RIFF" + b"\x10\x00\x00\x00" + b"AVI " + b"avi-payload"
        for filename, payload, expected_mime in (
            ("camera.mov", mov_bytes, "video/quicktime"),
            ("camera.avi", avi_bytes, "video/x-msvideo"),
        ):
            with self.subTest(filename=filename):
                saved = save_upload(BytesIO(payload), filename, self.media_dir)
                self.assertEqual(saved["mime_type"], expected_mime)
                self.assertEqual(saved["size_bytes"], len(payload))
                self.assertEqual(
                    saved["sha256"], __import__("hashlib").sha256(payload).hexdigest()
                )
                self.assertEqual(
                    resolve_media_path(self.media_dir, saved["stored_name"]).read_bytes(),
                    payload,
                )

    def test_existing_media_library_api_is_compatible_and_original_is_preserved(self):
        main_db = self.root / "main.sqlite3"
        app_dir = self.root / "app"
        app_dir.mkdir()
        ensure_media_schema(main_db, app_dir)
        asset = save_asset_bytes(
            main_db,
            app_dir,
            PNG_BYTES,
            original_name="original.png",
            mime_type="image/png",
        )
        self.assertEqual(len(list_media_assets(main_db)), 1)
        loaded = get_media_asset(main_db, asset["id"])
        self.assertIsNotNone(loaded)
        self.assertEqual(read_media_asset(app_dir, loaded), PNG_BYTES)
        self.assertTrue((get_media_root(app_dir) / asset["stored_name"]).is_file())

    def test_today_default_uses_selected_timezone_not_server_timezone(self):
        utc_now = datetime.fromisoformat("2026-12-06T23:30:00+00:00")
        self.assertEqual(_today_in_timezone("Europe/Moscow", utc_now).isoformat(), "2026-12-07")
        self.assertEqual(_today_in_timezone("America/Los_Angeles", utc_now).isoformat(), "2026-12-06")
        with self.assertRaisesRegex(ValueError, "Неизвестный часовой пояс"):
            _today_in_timezone("Not/A_Real_Zone", utc_now)
        with self.assertRaisesRegex(ValueError, "указанием часового пояса"):
            _today_in_timezone("Europe/Moscow", datetime(2026, 12, 6, 23, 30))

    def test_asset_upload_extension_comes_from_verified_mime_type(self):
        self.assertEqual(
            _asset_upload_name({"original_name": "cover.jpeg", "mime_type": "image/png"}),
            "cover.png",
        )
        self.assertEqual(
            _asset_upload_name({"original_name": "cover", "mime_type": "image/jpeg"}),
            "cover.jpg",
        )

    def test_shared_publication_preview_is_platform_neutral(self):
        preview = build_publication_preview(
            title="Заголовок",
            caption="Текст\\n#хэштег",
            description="Описание",
            platforms=["VK", "Telegram"],
            media_name="cover.png",
            media_type="image/png",
            scheduled_at="2026-12-12T09:00:00+00:00",
            timezone_name="Europe/Moscow",
        )
        self.assertEqual(preview["platforms"], ["VK", "Telegram"])
        self.assertEqual(preview["caption"], "Текст\\n#хэштег")
        self.assertEqual(preview["media_type"], "image/png")
        self.assertEqual(preview["timezone_name"], "Europe/Moscow")

    def test_shared_preview_renders_image_and_video_media(self):
        image_preview = build_publication_preview(
            title="Фото",
            caption="Подпись",
            media_name="cover.png",
            media_type="image/png",
        )
        video_preview = build_publication_preview(
            title="Видео",
            caption="Подпись",
            media_name="clip.mp4",
            media_type="video/mp4",
        )
        container = MagicMock()
        with (
            patch("publishing.integrated_ui.st.container", return_value=container),
            patch("publishing.integrated_ui.st.markdown"),
            patch("publishing.integrated_ui.st.write"),
            patch("publishing.integrated_ui.st.caption"),
            patch("publishing.integrated_ui.st.image") as image,
            patch("publishing.integrated_ui.st.video") as video,
        ):
            render_publication_preview(image_preview, b"image-bytes")
            image.assert_called_once()
            video.assert_not_called()
            image.reset_mock()
            render_publication_preview(video_preview, b"video-bytes")
            video.assert_called_once_with(b"video-bytes", format="video/mp4")
            image.assert_not_called()

    def test_vk_media_scope_uses_only_scopes_returned_by_vk(self):
        self.assertTrue(_vk_media_scope_available({
            "access_token": "hidden", "scope": "vkid.personal_info photos videos",
            "requested_scope": "vkid.personal_info",
        }))
        self.assertFalse(_vk_media_scope_available({
            "access_token": "hidden", "requested_scope": "vkid.personal_info photos videos",
        }))
        self.assertFalse(_vk_media_scope_available({
            "access_token": "hidden", "scope": "vkid.personal_info photos",
            "requested_scope": "vkid.personal_info photos videos",
        }))
        self.assertFalse(_vk_media_scope_available(None))

    def test_vk_media_token_can_be_checked_even_when_scope_metadata_is_absent(self):
        from publishing.integrated_ui import _vk_media_token_available, _vk_media_scope_status

        tokens = {"access_token": "hidden", "requested_scope": "photos videos"}
        self.assertTrue(_vk_media_token_available(tokens))
        self.assertFalse(_vk_media_scope_available(tokens))
        self.assertIn("не передал фактический список", _vk_media_scope_status(tokens))
        self.assertFalse(_vk_media_token_available({"requested_scope": "photos videos"}))

    def test_manual_vk_publish_records_remote_post_and_blocks_duplicate(self):
        create_jobs(
            self.db,
            platforms=["vk"],
            title="Заголовок VK",
            caption="Текст поста",
            status="draft",
        )
        job = list_jobs(self.db)[0]
        with patch(
            "publishing.integrated_ui.publish_vk_community_post",
            return_value={
                "group_id": "456",
                "post_id": 987,
                "url": "https://vk.com/wall-456_987",
            },
        ) as send:
            result = publish_vk_draft_job(self.db, job)
        send.assert_called_once_with(
            message="Заголовок VK\n\nТекст поста\n\n#smm #контент #продвижение #армавиртелеремонт #ремонтlcdtv #ремонтledtv #вейбкодинг #parfiloff #уверениготов",
            guid=job["job_id"],
        )
        self.assertEqual(result["post_id"], 987)
        delivery = get_delivery(self.db, job["job_id"])
        self.assertEqual(delivery["status"], "published")
        self.assertEqual(delivery["remote_post_id"], "987")
        self.assertEqual(delivery["remote_url"], "https://vk.com/wall-456_987")
        self.assertIn(
            "manual_publish_confirmed",
            [event["event_type"] for event in get_events(self.db, job["job_id"])],
        )
        with patch("publishing.integrated_ui.publish_vk_community_post") as send_again:
            with self.assertRaisesRegex(ValueError, "Повтор недоступен"):
                publish_vk_draft_job(self.db, job)
            send_again.assert_not_called()

    def test_bulk_draft_dispatches_to_existing_vk_and_telegram_adapters(self):
        vk_ids = create_jobs(
            self.db, platforms=["vk"], title="Bulk VK", caption="VK body", status="draft",
        )
        telegram_ids = create_jobs(
            self.db, platforms=["telegram"], title="Bulk Telegram", caption="Telegram body", status="draft",
        )
        jobs = {job["job_id"]: job for job in list_jobs(self.db)}
        with (
            patch(
                "publishing.integrated_ui.publish_vk_draft_job",
                return_value={"post_id": 321, "url": "https://vk.com/wall-1_321"},
            ) as vk_send,
            patch(
                "publishing.integrated_ui.publish_telegram_draft_job",
                return_value={"message_id": 654},
            ) as telegram_send,
        ):
            vk_result = publish_bulk_draft_job(
                self.db, jobs[vk_ids[0]], media_dir=self.media_dir, vk_user_token="vk-user-token",
            )
            telegram_result = publish_bulk_draft_job(
                self.db, jobs[telegram_ids[0]], media_dir=self.media_dir,
            )

        vk_send.assert_called_once_with(
            self.db, jobs[vk_ids[0]], media_dir=self.media_dir, user_token="vk-user-token",
        )
        telegram_send.assert_called_once_with(
            self.db, jobs[telegram_ids[0]], media_dir=self.media_dir,
        )
        self.assertEqual(vk_result["post_id"], 321)
        self.assertEqual(telegram_result["message_id"], 654)

    def test_bulk_immediate_dispatch_publishes_scheduled_vk_jobs_now(self):
        from publishing.integrated_ui import publish_bulk_draft_job

        job_ids = create_jobs(
            self.db, platforms=["vk"], title="Scheduled VK", caption="Future post",
            status="planned", scheduled_at_utc="2027-01-01T10:00:00+00:00",
        )
        job = list_jobs(self.db)[0]
        self.assertEqual(job["job_id"], job_ids[0])
        with patch(
            "publishing.integrated_ui.publish_vk_draft_job",
            return_value={"post_id": 321, "url": "https://vk.com/wall-1_321"},
        ) as send:
            result = publish_bulk_draft_job(self.db, job, media_dir=self.media_dir)
        send.assert_called_once_with(
            self.db, job, media_dir=self.media_dir, user_token=None,
        )
        self.assertEqual(result["post_id"], 321)

    def test_vk_success_is_not_reported_as_unconfirmed_when_queue_write_fails(self):
        from publishing.integrated_ui import VkAdapterError

        create_jobs(
            self.db, platforms=["vk"], title="VK persistence test",
            caption="Post body", status="draft",
        )
        job = list_jobs(self.db)[0]
        with (
            patch(
                "publishing.integrated_ui.publish_vk_community_post",
                return_value={"group_id": "456", "post_id": 991, "url": "https://vk.com/wall-456_991"},
            ) as send,
            patch("publishing.integrated_ui.mark_published", side_effect=RuntimeError("database write failed")),
            patch("publishing.integrated_ui.mark_failed") as mark_failed,
        ):
            with self.assertRaisesRegex(VkAdapterError, "VK подтвердил публикацию №991"):
                publish_vk_draft_job(self.db, job)

        send.assert_called_once()
        self.assertEqual(mark_failed.call_args.kwargs["error_code"], "VK_PUBLISHED_STATE_SAVE_FAILED")
        self.assertIn("Не отправляйте этот пост повторно", mark_failed.call_args.kwargs["safe_error_message"])

    def test_telegram_success_is_not_reported_as_unconfirmed_when_queue_write_fails(self):
        from publishing.telegram import TelegramAdapterError

        create_jobs(
            self.db, platforms=["telegram"], title="Telegram persistence test",
            caption="Message body", status="draft",
        )
        job = list_jobs(self.db)[0]
        with (
            patch("publishing.integrated_ui.is_telegram_configured", return_value=True),
            patch(
                "publishing.integrated_ui.publish_telegram_job",
                return_value={"message_id": 654, "chat_id": -100123},
            ) as send,
            patch("publishing.integrated_ui.mark_published", side_effect=RuntimeError("database write failed")),
            patch("publishing.integrated_ui.mark_failed") as mark_failed,
        ):
            with self.assertRaisesRegex(TelegramAdapterError, "Telegram подтвердил отправку сообщения 654"):
                publish_telegram_draft_job(self.db, job)

        send.assert_called_once()
        self.assertEqual(mark_failed.call_args.kwargs["error_code"], "TELEGRAM_PUBLISHED_STATE_SAVE_FAILED")
        self.assertIn("Не отправляйте сообщение повторно", mark_failed.call_args.kwargs["safe_error_message"])

    def test_manual_vk_publish_requires_user_media_authorization_for_attachments(self):
        with patch("publishing.integrated_ui.publish_vk_community_post") as send:
            with self.assertRaisesRegex(ValueError, "отдельную авторизацию VK"):
                publish_vk_draft_job(
                    self.db,
                    {"job_id": "job-with-media", "platform": "vk", "media_key": "media-1"},
                )
            send.assert_not_called()

    def test_manual_vk_publish_uploads_photo_then_posts_as_community(self):
        saved = save_upload(BytesIO(PNG_BYTES), "cover.png", self.media_dir)
        media_key = register_media(self.db, saved)
        create_jobs(
            self.db, platforms=["vk"], title="Фото VK", caption="Подпись",
            media_key=media_key, status="draft",
        )
        job = list_jobs(self.db)[0]
        with (
            patch("publishing.integrated_ui.get_vk_community_id", return_value="456"),
            patch(
                "publishing.integrated_ui.upload_vk_wall_photo",
                return_value={"attachment": "photo-456_789", "owner_id": "-456", "media_id": "789"},
            ) as upload,
            patch(
                "publishing.integrated_ui.publish_vk_community_post",
                return_value={"group_id": "456", "post_id": 990, "url": "https://vk.com/wall-456_990"},
            ) as send,
        ):
            result = publish_vk_draft_job(
                self.db, job, media_dir=self.media_dir, user_token="vk-user-media-token",
            )
        upload.assert_called_once()
        self.assertEqual(upload.call_args.kwargs["group_id"], "456")
        self.assertEqual(upload.call_args.kwargs["user_token"], "vk-user-media-token")
        send.assert_called_once_with(
            message="Фото VK\n\nПодпись\n\n#smm #контент #продвижение #армавиртелеремонт #ремонтlcdtv #ремонтledtv #вейбкодинг #parfiloff #уверениготов",
            guid=job["job_id"],
            attachments=["photo-456_789"],
        )
        self.assertEqual(result["post_id"], 990)
        self.assertEqual(get_delivery(self.db, job["job_id"])["status"], "published")

    def test_planner_handoff_can_copy_verified_media_into_publishing_store(self):
        from publishing.integrated_ui import create_draft_from_source_post

        result = create_draft_from_source_post(
            self.db,
            {
                "id": 77, "channel": "VK", "title": "Пост с фото",
                "content": "Описание", "hashtags": "#тест",
            },
            media_bytes=PNG_BYTES,
            media_name="planner-cover.png",
            media_type="image/png",
            media_dir=self.media_dir,
        )
        job = list_jobs(self.db)[0]
        self.assertTrue(result["media_attached"])
        self.assertTrue(job["media_key"])
        media_record = next(item for item in list_media(self.db) if item["media_key"] == job["media_key"])
        self.assertEqual(media_record["original_name"], "planner-cover.png")

    def test_manual_delivery_can_take_over_a_planned_pending_job_after_confirmation(self):
        create_jobs(
            self.db,
            platforms=["telegram"],
            title="Запланированное сообщение",
            status="planned",
            scheduled_at_utc="2026-12-20T10:00:00+00:00",
        )
        initialize_queue(self.db)
        job = list_jobs(self.db)[0]
        self.assertEqual(get_delivery(self.db, job["job_id"])["status"], "pending")

        claimed = claim_draft_job_for_manual_delivery(
            self.db, job["job_id"], worker_id="manual-confirmed-send"
        )
        self.assertEqual(claimed["delivery_status"], "processing")
        self.assertEqual(get_delivery(self.db, job["job_id"])["status"], "processing")
        with self.assertRaisesRegex(ValueError, "Вручную отправлять"):
            claim_draft_job_for_manual_delivery(
                self.db, job["job_id"], worker_id="manual-duplicate"
            )

    def test_manual_delivery_claim_rejects_platforms_without_manual_adapter(self):
        create_jobs(self.db, platforms=["youtube"], title="Не поддерживается вручную", status="draft")
        job = list_jobs(self.db)[0]
        with self.assertRaisesRegex(ValueError, "только для VK и Telegram"):
            claim_draft_job_for_manual_delivery(
                self.db, job["job_id"], worker_id="manual-test"
            )
        self.assertIsNone(get_delivery(self.db, job["job_id"]))

    def test_planner_handoff_creates_one_safe_draft_without_delivery(self):
        from publishing.integrated_ui import create_draft_from_source_post

        post = {
            "id": 42,
            "channel": "VK",
            "title": "Проверка передачи из календаря",
            "content": "Текст публикации",
            "hashtags": "#тест #ai_media_pro",
        }
        first = create_draft_from_source_post(self.db, post)
        second = create_draft_from_source_post(self.db, post)

        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["job_id"], second["job_id"])
        jobs = list_jobs(self.db)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["platform"], "vk")
        self.assertEqual(jobs[0]["status"], "draft")
        self.assertEqual(jobs[0]["source_post_id"], "42")
        self.assertEqual(jobs[0]["caption"], "Текст публикации\n\n#тест #ai_media_pro\n\n#smm #контент #продвижение #армавиртелеремонт #ремонтlcdtv #ремонтledtv #вейбкодинг #parfiloff #уверениготов")
        self.assertIsNone(get_delivery(self.db, first["job_id"]))

    def test_nan_values_are_not_rendered_as_literal_nan(self):
        self.assertEqual(_clean_text(float("nan")), "")
        self.assertEqual(_clean_text(None), "")
        self.assertEqual(_clean_text("NaT"), "")
        self.assertEqual(_clean_text("<NA>"), "")
        self.assertEqual(_clean_text("  Заголовок  "), "Заголовок")
        self.assertEqual(
            _post_label({"id": 7, "title": float("nan"), "pub_date": None}),
            "#7 · Без заголовка · без даты",
        )


if __name__ == "__main__":
    unittest.main()
