"""Offline SQLite tests for Metricool token/schedule persistence helpers."""
import tempfile
import unittest
from pathlib import Path

from publishing.metricool_store import (
    complete_gbp_schedule,
    get_gbp_schedule,
    mark_gbp_schedule_unknown,
    reserve_gbp_schedule,
    MetricoolStoreError,
)


class MetricoolStoreTests(unittest.TestCase):
    def test_schedule_reservation_is_one_shot_and_persisted(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "publishing.sqlite3")
            reserved, existing = reserve_gbp_schedule(
                db_path, "job-1", "fingerprint-1", "2026-12-13T00:35:00+00:00"
            )
            self.assertTrue(reserved)
            self.assertIsNone(existing)

            reserved_again, existing_again = reserve_gbp_schedule(
                db_path, "job-1", "fingerprint-1", "2026-12-13T00:35:00+00:00"
            )
            self.assertFalse(reserved_again)
            self.assertEqual(existing_again["status"], "submitting")

            complete_gbp_schedule(
                db_path,
                "job-1",
                metricool_post_id="post-123",
                planner_url="https://app.metricool.com/planner/123",
            )
            stored = get_gbp_schedule(db_path, "job-1")
            self.assertEqual(stored["status"], "scheduled")
            self.assertEqual(stored["metricool_post_id"], "post-123")
            self.assertEqual(stored["planner_url"], "https://app.metricool.com/planner/123")

            reserved_third, existing_third = reserve_gbp_schedule(
                db_path, "job-1", "changed-fingerprint", "2026-12-14T00:35:00+00:00"
            )
            self.assertFalse(reserved_third)
            self.assertEqual(existing_third["status"], "scheduled")
            self.assertEqual(existing_third["request_fingerprint"], "fingerprint-1")

    def test_schedule_cannot_be_marked_successful_without_remote_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "publishing.sqlite3")
            reserve_gbp_schedule(db_path, "job-no-confirm", "fingerprint", "2026-12-13T00:35:00+00:00")
            with self.assertRaisesRegex(MetricoolStoreError, "не вернул ID публикации"):
                complete_gbp_schedule(db_path, "job-no-confirm")
            stored = get_gbp_schedule(db_path, "job-no-confirm")
            self.assertEqual(stored["status"], "submitting")

    def test_schedule_completion_requires_existing_reservation(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "publishing.sqlite3")
            reserve_gbp_schedule(
                db_path, "existing-job", "fingerprint", "2026-12-13T00:35:00+00:00"
            )
            with self.assertRaisesRegex(MetricoolStoreError, "сохранить подтверждение"):
                complete_gbp_schedule(
                    db_path, "missing-job", metricool_post_id="post-123"
                )

    def test_unknown_result_blocks_duplicate_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "publishing.sqlite3")
            reserve_gbp_schedule(
                db_path, "job-2", "fingerprint-2", "2026-12-13T00:35:00+00:00"
            )
            mark_gbp_schedule_unknown(db_path, "job-2", "Check Metricool calendar.")
            stored = get_gbp_schedule(db_path, "job-2")
            self.assertEqual(stored["status"], "unknown")
            self.assertEqual(stored["safe_error_message"], "Check Metricool calendar.")
            reserved, existing = reserve_gbp_schedule(
                db_path, "job-2", "fingerprint-2", "2026-12-13T00:35:00+00:00"
            )
            self.assertFalse(reserved)
            self.assertEqual(existing["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
