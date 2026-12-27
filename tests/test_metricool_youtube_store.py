"""Offline tests for duplicate-safe YouTube Metricool schedule persistence."""
import tempfile
import unittest
from pathlib import Path

from publishing.metricool_store import (
    complete_youtube_schedule,
    get_youtube_schedule,
    mark_youtube_schedule_failed,
    mark_youtube_schedule_unknown,
    reserve_youtube_schedule,
)


class MetricoolYouTubeStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "publishing.sqlite3")

    def tearDown(self):
        self.temp.cleanup()

    def test_schedule_reservation_is_one_shot(self):
        reserved, existing = reserve_youtube_schedule(
            self.db_path, "job-1", "fingerprint-1", "2026-12-13T00:35:00+00:00"
        )
        self.assertTrue(reserved)
        self.assertIsNone(existing)
        retry, previous = reserve_youtube_schedule(
            self.db_path, "job-1", "fingerprint-1", "2026-12-13T00:35:00+00:00"
        )
        self.assertFalse(retry)
        self.assertEqual(previous["status"], "submitting")
        complete_youtube_schedule(
            self.db_path, "job-1", metricool_post_id="yt-123",
            planner_url="https://app.metricool.com/planner/yt-123",
        )
        stored = get_youtube_schedule(self.db_path, "job-1")
        self.assertEqual(stored["status"], "scheduled")
        self.assertEqual(stored["metricool_post_id"], "yt-123")

    def test_failed_and_unknown_submissions_are_not_retried(self):
        for job_id, status, marker in (
            ("job-failed", "failed", mark_youtube_schedule_failed),
            ("job-unknown", "unknown", mark_youtube_schedule_unknown),
        ):
            reserve_youtube_schedule(self.db_path, job_id, "fingerprint", "2026-12-13T00:35:00+00:00")
            marker(self.db_path, job_id, "Check Metricool calendar.")
            stored = get_youtube_schedule(self.db_path, job_id)
            self.assertEqual(stored["status"], status)
            retry, previous = reserve_youtube_schedule(
                self.db_path, job_id, "fingerprint", "2026-12-13T00:35:00+00:00"
            )
            self.assertFalse(retry)
            self.assertEqual(previous["status"], status)


if __name__ == "__main__":
    unittest.main()
