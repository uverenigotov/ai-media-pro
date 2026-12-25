from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from serp_monitor.business_registry import ensure_business_schema, list_businesses
from serp_monitor.query_discovery import (
    add_suggestion_as_draft,
    discover_query_suggestions,
    ensure_query_discovery_schema,
    list_query_suggestions,
)
from serp_monitor.query_registry import ensure_query_schema, list_query_targets
from serp_monitor.snapshot_store import ensure_serp_snapshot_schema


class ZmeelovQueryDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "zmeelov.sqlite3"
        ensure_business_schema(self.db)
        ensure_query_schema(self.db)
        ensure_serp_snapshot_schema(self.db)
        ensure_query_discovery_schema(self.db)
        businesses = list_businesses(self.db)
        self.business_id = next(x["business_id"] for x in businesses if x["slug"] == "armavirtele-remont")
        self.target = next(
            x for x in list_query_targets(self.db, business_id=self.business_id, include_inactive=True)
            if x["search_engine"] == "yandex" and x["is_active"]
        )

    def tearDown(self):
        self.temp.cleanup()

    def _insert_snapshot(self, snapshot_id, *, status="success", reliability="provider_measured", captured="2026-12-25T10:00:00+00:00"):
        import json
        with __import__("sqlite3").connect(self.db) as conn:
            conn.execute("""
                INSERT INTO serp_snapshot_headers
                    (snapshot_id,target_id,captured_at,provider,status,query_text,location_name,
                     country_code,search_engine,language,http_status,organic_count,ad_count,
                     raw_result_count,reliability,metadata_json)
                VALUES (?, ?, ?, 'test-provider', ?, ?, ?, ?, ?, ?, 200, 2, 0, 2, ?, '{}')
            """, (
                snapshot_id, self.target["target_id"], captured, status,
                self.target["keyword"], self.target["location_name"], self.target["country_code"],
                self.target["search_engine"], self.target["language"], reliability,
            ))
            rows = [
                ("organic", 1, "one.example", "https://one.example/page", "Ремонт матриц телевизоров — услуги", "Профессиональный ремонт матриц телевизоров и диагностика экранов."),
                ("organic", 2, "two.example", "https://two.example/service", "Ремонт матриц телевизоров в сервисе", "Ремонт матриц телевизоров, диагностика и обслуживание техники."),
            ]
            for row in rows:
                conn.execute("""
                    INSERT INTO serp_snapshot_results
                        (snapshot_id,result_type,position,domain,result_url,result_title,snippet,
                         ad_text,advertiser,display_url,is_owned,site_id,raw_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, '', '', '', 0, NULL, '{}')
                """, (snapshot_id, *row))

    def test_discovers_repeated_phrases_from_successful_measured_snapshots(self):
        self._insert_snapshot("snap-1")
        found = discover_query_suggestions(self.db, self.target)
        phrases = {x["keyword"] for x in found}
        self.assertIn("ремонт матриц", phrases)
        self.assertTrue(all(x["distinct_domains"] >= 2 for x in found))
        saved = list_query_suggestions(self.db, business_id=self.business_id, source_target_id=self.target["target_id"])
        self.assertTrue(saved)
        self.assertTrue(all(x["status"] == "new" for x in saved))

    def test_excludes_partial_and_assisted_snapshots(self):
        self._insert_snapshot("partial-1", status="partial")
        self._insert_snapshot("assistant-1", reliability="unverified_assistant_observation")
        self.assertEqual(discover_query_suggestions(self.db, self.target), [])

    def test_adds_suggestion_only_as_inactive_target(self):
        self._insert_snapshot("snap-draft")
        discover_query_suggestions(self.db, self.target)
        suggestion = next(
            row for row in list_query_suggestions(self.db, source_target_id=self.target["target_id"])
            if row["keyword"] == "ремонт матриц"
        )
        result = add_suggestion_as_draft(self.db, suggestion["suggestion_id"])
        self.assertEqual(result["status"], "added_as_draft")
        target = next(row for row in list_query_targets(self.db, business_id=self.business_id) if row["target_id"] == result["target_id"])
        self.assertEqual(target["is_active"], 0)


if __name__ == "__main__":
    unittest.main()
