from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from serp_monitor.business_registry import list_businesses
from serp_monitor.competitor_monitor import (
    ensure_competitor_schema,
    import_chatgpt_snapshot,
    list_competitor_observations,
    list_competitors,
    normalize_domain,
    record_competitor_observation,
)
from serp_monitor.query_registry import list_query_targets


class ZmeelovCompetitorMonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "data" / "serp_monitor.sqlite3"
        ensure_competitor_schema(self.db_path)
        self.target_id = list_query_targets(self.db_path)[0]["target_id"]

    def tearDown(self):
        self.temp.cleanup()

    def test_normalizes_www_and_scheme(self):
        self.assertEqual(normalize_domain("https://www.example.ru/path"), "example.ru")
        self.assertEqual(normalize_domain("example.ru"), "example.ru")

    def test_rejects_invalid_domain(self):
        with self.assertRaises(ValueError):
            normalize_domain("not a domain")

    def test_records_organic_and_ad_history_for_same_competitor(self):
        organic_id = record_competitor_observation(
            self.db_path, target_id=self.target_id, result_type="organic",
            website="https://www.example.ru/service", position=3,
            source="test_import", display_name="Example",
            page_url="https://example.ru/service", result_title="Ремонт техники",
        )
        ad_id = record_competitor_observation(
            self.db_path, target_id=self.target_id, result_type="ad",
            website="example.ru", position=1, source="test_import",
            display_name="Example", ad_text="Ремонт телевизоров — звоните",
        )
        competitors = list_competitors(self.db_path, target_id=self.target_id)
        self.assertEqual(len(competitors), 1)
        self.assertEqual(competitors[0]["canonical_domain"], "example.ru")
        self.assertEqual(competitors[0]["organic_count"], 1)
        self.assertEqual(competitors[0]["ad_count"], 1)
        history = list_competitor_observations(self.db_path, target_id=self.target_id)
        self.assertEqual({row["observation_id"] for row in history}, {organic_id, ad_id})
        self.assertEqual({row["result_type"] for row in history}, {"organic", "ad"})

    def test_rejects_unknown_target_invalid_kind_and_position(self):
        with self.assertRaises(ValueError):
            record_competitor_observation(
                self.db_path, target_id=99999, result_type="organic",
                website="example.ru", position=1, source="test",
            )
        with self.assertRaises(ValueError):
            record_competitor_observation(
                self.db_path, target_id=self.target_id, result_type="paid",
                website="example.ru", position=1, source="test",
            )
        with self.assertRaises(ValueError):
            record_competitor_observation(
                self.db_path, target_id=self.target_id, result_type="organic",
                website="example.ru", position=0, source="test",
            )

    def test_imports_chatgpt_yandex_snapshot_as_unverified_observations(self):
        target = next(
            row for row in list_query_targets(self.db_path, include_inactive=True)
            if row["search_engine"] == "yandex"
        )
        result = import_chatgpt_snapshot(
            self.db_path,
            target,
            {
                "query": target["keyword"],
                "location": target["location_name"],
                "country_code": target["country_code"],
                "search_engine": "yandex",
                "checked_at": "2026-12-22T10:00:00Z",
                "organic": [{
                    "position": 1,
                    "url": "https://competitor.example/page",
                    "title": "Конкурент",
                    "snippet": "Описание",
                }],
                "ads": [],
            },
        )
        observations = list_competitor_observations(self.db_path, target_id=target["target_id"])
        self.assertEqual(result["organic_count"], 1)
        self.assertEqual(len(observations), 1)
        self.assertEqual(observations[0]["source"], "chatgpt_assisted")
        self.assertEqual(
            observations[0]["metadata"]["rank_reliability"],
            "unverified_assistant_observation",
        )


if __name__ == "__main__":
    unittest.main()
