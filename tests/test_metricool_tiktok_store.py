"""Offline tests for duplicate-safe TikTok Metricool schedule persistence."""
import tempfile
import unittest
from pathlib import Path

from publishing.metricool_store import (
    complete_tiktok_schedule,
    get_tiktok_schedule,
    mark_tiktok_schedule_failed,
    mark_tiktok_schedule_unknown,
    reserve_tiktok_schedule,
)


class MetricoolTikTokStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "publishing.sqlite3")

    def tearDown(self):
        self.temp.cleanup()

    def test_schedule_reservation_is_one_shot(self):
        reserved, existing = reserve_tiktok_schedule(
            self.db_path, "job-1", "fingerprint-1", "2026-12-13T00:35:00+00:00"
        )
        self.assertTrue(reserved)
        self.assertIsNone(existing)
        reserved_again, existing_again = reserve_tiktok_schedule(
            self.db_path, "job-1", "fingerprint-1", "2026-12-13T00:35:00+00:00"
        )
        self.assertFalse(reserved_again)
        self.assertEqual(existing_again["status"], "submitting")
        complete_tiktok_schedule(
            self.db_path, "job-1",
            metricool_post_id="post-123",
            planner_url="https://app.metricool.com/planner/123",
        )
        stored = get_tiktok_schedule(self.db_path, "job-1")
        self.assertEqual(stored["status"], "scheduled")
        self.assertEqual(stored["metricool_post_id"], "post-123")
        self.assertEqual(stored["planner_url"], "https://app.metricool.com/planner/123")

    def test_failed_and_unknown_submissions_are_not_retried(self):
        for job_id, marker, mark in (
            ("job-failed", "failed", mark_tiktok_schedule_failed),
            ("job-unknown", "unknown", mark_tiktok_schedule_unknown),
        ):
            reserve_tiktok_schedule(self.db_path, job_id, "fingerprint", "2026-12-13T00:35:00+00:00")
            mark(self.db_path, job_id, "Check Metricool calendar.")
            stored = get_tiktok_schedule(self.db_path, job_id)
            self.assertEqual(stored["status"], marker)
            self.assertEqual(stored["safe_error_message"], "Check Metricool calendar.")
            retry, previous = reserve_tiktok_schedule(
                self.db_path, job_id, "fingerprint", "2026-12-13T00:35:00+00:00"
            )
            self.assertFalse(retry)
            self.assertEqual(previous["status"], marker)


if __name__ == "__main__":
    unittest.main()
