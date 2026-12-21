from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from publishing.queue import get_delivery, initialize_queue
from publishing.scheduler import run_vk_worker
from publishing.store import create_jobs, initialize
from social_connector.vk import VkAdapterError


class PublishingSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = self.root / "publishing.sqlite3"
        self.media_dir = self.root / "publishing_media"
        initialize(self.db)
        initialize_queue(self.db)
        self.previous = {
            key: os.environ.get(key)
            for key in ("SOCIAL_CONNECTOR_VK_COMMUNITY_TOKEN", "SOCIAL_CONNECTOR_VK_COMMUNITY_ID")
        }
        os.environ["SOCIAL_CONNECTOR_VK_COMMUNITY_TOKEN"] = "dedicated-community-test-token"
        os.environ["SOCIAL_CONNECTOR_VK_COMMUNITY_ID"] = "123456"

    def tearDown(self):
        for key, value in self.previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.temp.cleanup()

    def test_vk_worker_publishes_only_due_vk_text_jobs(self):
        job_ids = create_jobs(
            self.db, platforms=["vk", "telegram"], title="Scheduled VK post",
            caption="Caption", status="planned",
            scheduled_at_utc="2026-12-01T10:00:00+00:00",
        )
        initialize_queue(self.db)
        now = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
        with (
            patch("publishing.scheduler.is_vk_community_configured", return_value=True),
            patch(
                "publishing.scheduler.publish_vk_community_post",
                return_value={"post_id": 77, "url": "https://vk.com/wall-123456_77"},
            ) as publish,
        ):
            results = run_vk_worker(self.db, self.media_dir, worker_id="vk-test-worker", now=now)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "published")
        publish.assert_called_once()
        self.assertEqual(get_delivery(self.db, job_ids[0])["status"], "published")
        self.assertEqual(get_delivery(self.db, job_ids[1])["status"], "pending")

    def test_vk_worker_marks_uncertain_delivery_without_retry(self):
        job_id = create_jobs(
            self.db, platforms=["vk"], title="Uncertain VK post", caption="Caption",
            status="planned", scheduled_at_utc="2026-12-01T10:00:00+00:00",
        )[0]
        initialize_queue(self.db)
        now = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
        with (
            patch("publishing.scheduler.is_vk_community_configured", return_value=True),
            patch("publishing.scheduler.publish_vk_community_post", side_effect=VkAdapterError("provider timeout")),
        ):
            results = run_vk_worker(self.db, self.media_dir, worker_id="vk-test-worker", now=now)
        self.assertEqual(results[0]["status"], "unknown")
        delivery = get_delivery(self.db, job_id)
        self.assertEqual(delivery["status"], "failed")
        self.assertEqual(delivery["last_error_code"], "VK_DELIVERY_UNCONFIRMED")
        self.assertEqual(delivery["attempts"], 1)


if __name__ == "__main__":
    unittest.main()
