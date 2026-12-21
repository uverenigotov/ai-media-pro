from __future__ import annotations

from contextlib import contextmanager
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from publishing.queue import claim_due_jobs, get_delivery, initialize_queue
from publishing.store import create_jobs, initialize, register_media
from publishing.telegram import TelegramAdapterError
from publishing.worker import run_telegram_worker


class TelegramWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = self.root / "publishing.sqlite3"
        self.media_dir = self.root / "publishing_media"
        initialize(self.db)
        initialize_queue(self.db)
        self.previous = {
            key: os.environ.get(key)
            for key in ("PUBLISHING_TELEGRAM_BOT_TOKEN", "PUBLISHING_TELEGRAM_CHAT_ID")
        }
        os.environ["PUBLISHING_TELEGRAM_BOT_TOKEN"] = "dedicated-test-token"
        os.environ["PUBLISHING_TELEGRAM_CHAT_ID"] = "-100123456"

    def tearDown(self):
        for key, value in self.previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.temp.cleanup()

    def test_worker_publishes_only_due_telegram_jobs(self):
        ids = create_jobs(
            self.db,
            platforms=["telegram", "vk"],
            title="Scheduled post",
            caption="Caption",
            status="planned",
            scheduled_at_utc="2026-12-01T10:00:00+00:00",
        )
        initialize_queue(self.db)
        now = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)

        with patch(
            "publishing.worker.publish_job",
            return_value={"message_id": 777, "chat_id": -100123456, "platform": "telegram"},
        ) as send:
            results = run_telegram_worker(
                self.db, self.media_dir, worker_id="test-worker", now=now
            )

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "published")
        send.assert_called_once()
        self.assertEqual(get_delivery(self.db, ids[0])["status"], "published")
        self.assertEqual(get_delivery(self.db, ids[1])["status"], "pending")

    def test_worker_marks_failed_without_unsafe_retry(self):
        job_id = create_jobs(
            self.db,
            platforms=["telegram"],
            title="Scheduled post",
            status="planned",
            scheduled_at_utc="2026-12-01T10:00:00+00:00",
        )[0]
        initialize_queue(self.db)
        now = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)

        with patch(
            "publishing.worker.publish_job",
            side_effect=TelegramAdapterError("Telegram не подтвердил публикацию."),
        ):
            results = run_telegram_worker(
                self.db, self.media_dir, worker_id="test-worker", now=now
            )

        self.assertEqual(results[0]["status"], "failed")
        delivery = get_delivery(self.db, job_id)
        self.assertEqual(delivery["status"], "failed")
        self.assertEqual(delivery["attempts"], 1)

    def test_worker_distinguishes_confirmed_send_from_queue_persistence_failure(self):
        job_id = create_jobs(
            self.db,
            platforms=["telegram"],
            title="Confirmed but not recorded",
            status="planned",
            scheduled_at_utc="2026-12-01T10:00:00+00:00",
        )[0]
        initialize_queue(self.db)
        now = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)

        with (
            patch(
                "publishing.worker.publish_job",
                return_value={"message_id": 779, "chat_id": -100123456},
            ) as send,
            patch("publishing.worker.mark_published", side_effect=RuntimeError("simulated DB write failure")),
        ):
            results = run_telegram_worker(
                self.db, self.media_dir, worker_id="test-worker", now=now
            )

        send.assert_called_once()
        self.assertEqual(results[0]["status"], "published_state_unrecorded")
        self.assertEqual(results[0]["remote_post_id"], "779")
        delivery = get_delivery(self.db, job_id)
        self.assertEqual(delivery["status"], "failed")
        self.assertEqual(delivery["last_error_code"], "TELEGRAM_PUBLISHED_STATE_SAVE_FAILED")
        self.assertIn("Не отправляйте сообщение повторно", delivery["safe_error_message"])

    def test_telegram_worker_blocks_expired_lease_without_touching_other_platforms(self):
        ids = create_jobs(
            self.db,
            platforms=["telegram", "vk"],
            title="Scheduled post",
            status="planned",
            scheduled_at_utc="2026-12-01T10:00:00+00:00",
        )
        initialize_queue(self.db)
        first_now = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
        claim_due_jobs(
            self.db,
            "shared-test-worker",
            now=first_now,
            lease_seconds=1,
        )
        later = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)

        with patch(
            "publishing.worker.publish_job",
            return_value={"message_id": 778, "chat_id": -100123456, "platform": "telegram"},
        ) as send:
            run_telegram_worker(
                self.db, self.media_dir, worker_id="telegram-worker", now=later
            )

        send.assert_not_called()
        telegram_delivery = get_delivery(self.db, ids[0])
        self.assertEqual(telegram_delivery["status"], "failed")
        self.assertEqual(telegram_delivery["last_error_code"], "WORKER_LEASE_EXPIRED")
        self.assertEqual(get_delivery(self.db, ids[1])["status"], "processing")

    def test_worker_refuses_to_claim_jobs_without_credentials(self):
        job_id = create_jobs(
            self.db,
            platforms=["telegram"],
            title="Scheduled post",
            status="planned",
            scheduled_at_utc="2026-12-01T10:00:00+00:00",
        )[0]
        initialize_queue(self.db)
        os.environ.pop("PUBLISHING_TELEGRAM_BOT_TOKEN", None)

        with self.assertRaises(TelegramAdapterError):
            run_telegram_worker(self.db, self.media_dir)

        self.assertEqual(get_delivery(self.db, job_id)["status"], "pending")


    def test_worker_materializes_remote_media_only_for_delivery_attempt(self):
        media = {
            "media_key": "remote-media-key",
            "original_name": "remote-cover.png",
            "stored_name": "yandex_disk:publishing_remote.png",
            "mime_type": "image/png",
            "size_bytes": 100,
            "sha256": "remote-sha256",
        }
        media_key = register_media(self.db, media)
        job_id = create_jobs(
            self.db,
            platforms=["telegram"],
            title="Remote media post",
            caption="Caption",
            media_key=media_key,
            status="planned",
            scheduled_at_utc="2026-12-01T10:00:00+00:00",
        )[0]
        initialize_queue(self.db)
        now = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)

        @contextmanager
        def fake_materialize(root, stored_media):
            self.assertEqual(stored_media["stored_name"], "yandex_disk:publishing_remote.png")
            yield self.root / "temporary-remote-cover.png"

        with patch("publishing.worker.materialize_media", side_effect=fake_materialize) as materialize:
            with patch(
                "publishing.worker.publish_job",
                return_value={"message_id": 991, "chat_id": -100123456, "platform": "telegram"},
            ) as send:
                results = run_telegram_worker(
                    self.db, self.media_dir, worker_id="remote-worker", now=now
                )

        self.assertEqual(results[0]["job_id"], job_id)
        self.assertEqual(results[0]["status"], "published")
        materialize.assert_called_once()
        send.assert_called_once()
        self.assertEqual(get_delivery(self.db, job_id)["status"], "published")


if __name__ == "__main__":
    unittest.main()
