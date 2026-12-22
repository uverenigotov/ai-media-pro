from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from serp_monitor.business_registry import (
    ensure_business_schema,
    list_business_sites,
)


class ZmeelovBusinessSitesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "data" / "serp_monitor.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def test_seeds_five_project_sites_idempotently_and_keeps_primary_per_project(self):
        ensure_business_schema(self.db_path)
        first = list_business_sites(self.db_path)
        ensure_business_schema(self.db_path)
        second = list_business_sites(self.db_path)
        self.assertEqual(len(first), 5)
        self.assertEqual(len(second), 5)
        armavir = [row for row in second if row["business_slug"] == "armavirtele-remont"]
        vibe = [row for row in second if row["business_slug"] == "vibe-coding"]
        self.assertEqual(len(armavir), 4)
        self.assertEqual(len(vibe), 1)
        self.assertEqual([row["url"] for row in armavir if row["is_primary"]],
                         ["https://armavirteleremont.github.io/remontledtv/"])
        self.assertEqual([row["url"] for row in vibe if row["is_primary"]],
                         ["https://uverenigotov.github.io/vibe-coding/"])
        self.assertEqual(
            {row["url"] for row in second},
            {
                "https://armavirteleremont.github.io/remontledtv/",
                "http://parfiloff.wixsite.com/armavirteleremont",
                "https://armavirteleremont-tuapsinskaja-503.clients.site/",
                "https://remontledtv.clients.site/",
                "https://uverenigotov.github.io/vibe-coding/",
            },
        )

    def test_filter_by_business_id(self):
        ensure_business_schema(self.db_path)
        all_sites = list_business_sites(self.db_path)
        armavir_id = next(row["business_id"] for row in all_sites if row["business_slug"] == "armavirtele-remont")
        vibe_id = next(row["business_id"] for row in all_sites if row["business_slug"] == "vibe-coding")
        self.assertEqual(len(list_business_sites(self.db_path, armavir_id)), 4)
        self.assertEqual(len(list_business_sites(self.db_path, vibe_id)), 1)
        self.assertEqual(list_business_sites(self.db_path, 99999), [])


if __name__ == "__main__":
    unittest.main()
