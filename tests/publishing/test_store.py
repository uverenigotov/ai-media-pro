import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from publishing.store import create_jobs, initialize, list_jobs, normalize_schedule


class PublishingStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "publishing.sqlite3"
        initialize(self.db)

    def tearDown(self):
        self.temp.cleanup()

    def test_creates_one_job_per_platform(self):
        ids = create_jobs(
            self.db,
            platforms=["youtube", "telegram", "youtube"],
            title="Demo",
            status="draft",
        )
        self.assertEqual(len(ids), 2)
        self.assertEqual({row["platform"] for row in list_jobs(self.db)}, {"youtube", "telegram"})

    def test_all_nine_platforms_are_accepted(self):
        platforms = [
            "youtube", "tiktok", "instagram", "facebook", "vk", "telegram",
            "max", "google_business_profile", "yandex_maps",
        ]
        ids = create_jobs(self.db, platforms=platforms, title="All platforms")
        self.assertEqual(len(ids), 9)
        self.assertEqual({row["platform"] for row in list_jobs(self.db)}, set(platforms))

    def test_planned_job_requires_time(self):
        with self.assertRaises(ValueError):
            create_jobs(self.db, platforms=["youtube"], status="planned")

    def test_schedule_is_normalized_to_utc(self):
        value = normalize_schedule(datetime(2026, 12, 3, 15, 0), "Europe/Moscow")
        self.assertTrue(value.startswith("2026-12-03T12:00:00+00:00"))

    def test_invalid_timezone_is_rejected(self):
        with self.assertRaises(ValueError):
            normalize_schedule(datetime(2026, 12, 3, 15, 0), "Mars/Olympus")


if __name__ == "__main__":
    unittest.main()
