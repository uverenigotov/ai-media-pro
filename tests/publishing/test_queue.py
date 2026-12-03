import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from publishing.queue import (
    claim_due_jobs, get_delivery, initialize_queue, list_due_jobs,
    mark_failed, mark_published,
)
from publishing.store import create_jobs, initialize


class PublicationQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "publishing.sqlite3"
        initialize(self.db)
        initialize_queue(self.db)
        self.now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)

    def tearDown(self):
        self.temp.cleanup()

    def _planned(self, when="2026-12-02T11:00:00+00:00"):
        ids = create_jobs(
            self.db, platforms=["youtube"], title="Queue test",
            status="planned", scheduled_at_utc=when,
        )
        initialize_queue(self.db)
        return ids[0]

    def test_due_job_is_listed_without_claiming(self):
        job_id = self._planned()
        rows = list_due_jobs(self.db, now=self.now)
        self.assertEqual([row["job_id"] for row in rows], [job_id])
        self.assertEqual(get_delivery(self.db, job_id)["status"], "pending")

    def test_claim_and_publish_lifecycle(self):
        job_id = self._planned()
        claimed = claim_due_jobs(self.db, "worker-a", now=self.now)
        self.assertEqual(len(claimed), 1)
        self.assertEqual(claimed[0]["job_id"], job_id)
        mark_published(self.db, job_id, worker_id="worker-a", remote_post_id="remote-1", now=self.now)
        delivery = get_delivery(self.db, job_id)
        self.assertEqual(delivery["status"], "published")
        self.assertEqual(delivery["remote_post_id"], "remote-1")

    def test_retryable_failure_returns_to_pending(self):
        job_id = self._planned()
        claim_due_jobs(self.db, "worker-a", now=self.now)
        status = mark_failed(
            self.db, job_id, worker_id="worker-a", error_code="temporary",
            safe_error_message="Временная ошибка", retryable=True,
            now=self.now, retry_delay_seconds=30,
        )
        self.assertEqual(status, "pending")
        self.assertEqual(get_delivery(self.db, job_id)["attempts"], 1)

    def test_permanent_failure_is_terminal(self):
        job_id = self._planned()
        claim_due_jobs(self.db, "worker-a", now=self.now)
        status = mark_failed(
            self.db, job_id, worker_id="worker-a", error_code="forbidden",
            safe_error_message="Нет доступа", retryable=False, now=self.now,
        )
        self.assertEqual(status, "failed")

    def test_future_job_is_not_claimed(self):
        self._planned("2026-12-02T13:00:00+00:00")
        self.assertEqual(claim_due_jobs(self.db, "worker-a", now=self.now), [])

    def test_second_worker_cannot_claim_same_job(self):
        self._planned()
        self.assertEqual(len(claim_due_jobs(self.db, "worker-a", now=self.now)), 1)
        self.assertEqual(claim_due_jobs(self.db, "worker-b", now=self.now), [])


if __name__ == "__main__":
    unittest.main()
