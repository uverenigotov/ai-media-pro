from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from serp_monitor.competitor_monitor import ensure_competitor_schema, scan_competitor_target, list_competitor_observations
from serp_monitor.query_registry import list_query_targets, list_position_history
from serp_monitor.snapshot_store import (
    list_owned_site_observations, list_serp_run_journal, list_serp_snapshots,
)


class SerpSnapshotStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "serp.sqlite3"
        ensure_competitor_schema(self.db)
        self.target = next(t for t in list_query_targets(self.db)
                           if t["business_slug"] == "armavirtele-remont"
                           and t["search_engine"] == "google")

    def tearDown(self):
        self.temp.cleanup()

    @patch("serp_monitor.serp_providers.fetch_target_serp")
    def test_saves_full_snapshot_positions_and_separates_owned_site(self, mocked):
        mocked.return_value = {
            "provider": "serpapi_google", "http_status": 200,
            "checked_at": "2026-12-22T20:00:00Z",
            "organic": [
                {"position": 2, "url": "https://armavirteleremont.github.io/remontledtv/",
                 "title": "Собственный сайт", "snippet": "Описание"},
                {"position": 3, "url": "https://competitor.example/repair",
                 "title": "Конкурент", "snippet": "Описание конкурента"},
            ],
            "ads": [{"position": 1, "url": "https://advertiser.example/",
                     "title": "Объявление", "ad_text": "Текст рекламы"}],
            "raw_result_count": 3, "warnings": [],
        }
        result = scan_competitor_target(self.db, self.target, {})
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["http_status"], 200)
        snapshots = list_serp_snapshots(self.db, self.target["target_id"])
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(len(snapshots[0]["results"]), 3)
        owned = [r for r in snapshots[0]["results"] if r["is_owned"]]
        self.assertEqual(len(owned), 1)
        self.assertEqual(owned[0]["position"], 2)
        own_history = list_owned_site_observations(self.db)
        self.assertEqual(len(own_history), 1)
        self.assertEqual(own_history[0]["position"], 2)
        competitors = list_competitor_observations(self.db, target_id=self.target["target_id"])
        self.assertEqual({r["canonical_domain"] for r in competitors},
                         {"competitor.example", "advertiser.example"})
        position_history = list_position_history(self.db, self.target["target_id"])
        self.assertEqual(len(position_history), 2)
        journal = list_serp_run_journal(self.db, self.target["target_id"])
        self.assertEqual(len(journal), 1)
        self.assertEqual(journal[0]["http_status"], 200)
        self.assertEqual(journal[0]["status"], "success")

    @patch("serp_monitor.serp_providers.fetch_target_serp")
    def test_failed_provider_request_is_written_to_run_journal(self, mocked):
        class ProviderFailure(RuntimeError):
            http_status = 429
            error_type = "HTTPError"
        mocked.side_effect = ProviderFailure("HTTP 429: quota exceeded")
        with self.assertRaises(ProviderFailure):
            scan_competitor_target(self.db, self.target, {})
        journal = list_serp_run_journal(self.db, self.target["target_id"])
        self.assertEqual(len(journal), 1)
        self.assertEqual(journal[0]["status"], "error")
        self.assertEqual(journal[0]["http_status"], 429)
        self.assertEqual(journal[0]["error_type"], "HTTPError")
        self.assertIn("quota exceeded", journal[0]["error_message"])


if __name__ == "__main__":
    unittest.main()
