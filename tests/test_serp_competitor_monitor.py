from __future__ import annotations

import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from serp_monitor.business_registry import list_businesses
from serp_monitor.competitor_monitor import (
    ensure_competitor_schema,
    import_chatgpt_snapshot,
    list_competitor_observations,
    list_competitors,
    list_cached_assisted_snapshots,
    normalize_domain,
    record_competitor_observation,
    _yandex_scan_configuration,
    scan_competitor_target,
    scan_competitor_target_pair,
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

    def test_yandex_scan_is_enabled_only_for_configured_xmlstock(self):
        class FakeStreamlit:
            def __init__(self, secrets):
                self.secrets = secrets

        provider, ready = _yandex_scan_configuration(FakeStreamlit({
            "YANDEX_SERP_PROVIDER": "xmlstock",
            "XMLSTOCK_USER_ID": "test-user",
            "XMLSTOCK_API_KEY": "test-key",
        }))
        self.assertEqual(provider, "xmlstock")
        self.assertTrue(ready)

        provider, ready = _yandex_scan_configuration(FakeStreamlit({
            "YANDEX_SERP_PROVIDER": "xmlstock",
            "XMLSTOCK_USER_ID": "test-user",
        }))
        self.assertEqual(provider, "xmlstock")
        self.assertFalse(ready)

    def test_official_yandex_search_api_is_not_enabled_by_ui(self):
        class FakeStreamlit:
            secrets = {"YANDEX_SERP_PROVIDER": "yandex_search_api"}

        provider, ready = _yandex_scan_configuration(FakeStreamlit())
        self.assertEqual(provider, "yandex_search_api")
        self.assertFalse(ready)

    def test_normalizes_www_and_scheme(self):
        self.assertEqual(normalize_domain("https://www.example.ru/path"), "example.ru")
        self.assertEqual(normalize_domain("example.ru"), "example.ru")

    def test_normalizes_internationalized_domain_from_xmlstock_url(self):
        url = "https://www.пример.рф/ремонт"
        expected = "xn--e1afmkfd.xn--p1ai"
        self.assertEqual(normalize_domain(url), expected)

        observation_id = record_competitor_observation(
            self.db_path, target_id=self.target_id, result_type="organic",
            website=url, position=4, source="xmlstock_yandex",
            page_url=url, result_title="Пример",
        )
        history = list_competitor_observations(
            self.db_path, target_id=self.target_id
        )
        saved = next(row for row in history if row["observation_id"] == observation_id)
        self.assertEqual(saved["canonical_domain"], expected)

    def test_preserves_non_transitional_idna_hostname(self):
        self.assertEqual(normalize_domain("faß.de"), "xn--fa-hia.de")
        self.assertEqual(normalize_domain("fass.de"), "fass.de")

    def test_normalizes_internationalized_domain_to_idna_ascii(self):
        expected = "ремонт-тв.рф".encode("idna").decode("ascii")
        self.assertEqual(normalize_domain("https://ремонт-тв.рф/услуги"), expected)

    def test_rejects_invalid_domain(self):
        with self.assertRaises(ValueError):
            normalize_domain("not a domain")

    def test_rejects_whitespace_padded_hostname(self):
        with self.assertRaises(ValueError):
            normalize_domain("https:// example.ru")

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

    def test_empty_database_initializes_assisted_cache_before_read(self):
        empty_db = Path(self.temp.name) / "fresh" / "serp_monitor.sqlite3"
        self.assertEqual(list_cached_assisted_snapshots(empty_db), [])
        import sqlite3
        conn = sqlite3.connect(empty_db)
        try:
            tables = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        finally:
            conn.close()
        self.assertIn("serp_assisted_snapshot_cache", tables)
        self.assertIn("serp_assisted_snapshot_cache_results", tables)

    def test_caches_snapshot_independent_of_selected_target(self):
        target = next(
            row for row in list_query_targets(self.db_path, include_inactive=True)
            if row["search_engine"] == "yandex"
        )
        entry = {
            "snapshot_id": "unassigned-snapshot-001",
            "target": {
                "query": "другая поисковая фраза",
                "location": "Москва",
                "country_code": "RU",
                "search_engine": "yandex",
            },
            "snapshot": {
                "checked_at": "2026-12-22T10:00:00Z",
                "organic": [{
                    "position": 1,
                    "url": "https://competitor.example/page",
                    "title": "Конкурент",
                    "snippet": "Описание",
                }],
                "ads": [],
            },
            "provider": "chatgpt_assisted",
            "reliability": "unverified_assistant_observation",
        }
        from serp_monitor.competitor_monitor import cache_neon_assisted_snapshots
        result = cache_neon_assisted_snapshots(self.db_path, [entry])
        snapshots = list_cached_assisted_snapshots(self.db_path)
        self.assertEqual(result["imported"], 1)
        self.assertNotEqual(entry["target"]["query"], target["keyword"])
        self.assertEqual(snapshots[0]["query_text"], "другая поисковая фраза")
        self.assertEqual(snapshots[0]["location_name"], "Москва")
        self.assertEqual(snapshots[0]["reliability"], "unverified_assistant_observation")
        self.assertEqual(len(snapshots[0]["results"]), 1)

    def test_neon_snapshot_cache_is_idempotent(self):
        entry = {
            "snapshot_id": "receiver-snapshot-001",
            "target": {
                "query": "ремонт телевизоров Армавир",
                "location": "Армавир",
                "search_engine": "yandex",
            },
            "snapshot": {
                "checked_at": "2026-12-23T02:33:57Z",
                "organic": [{
                    "position": 1, "url": "https://example.ru/",
                    "title": "Пример", "snippet": "Описание",
                }],
                "ads": [],
            },
            "provider": "chatgpt_assisted",
            "reliability": "unverified_assistant_observation",
        }
        from serp_monitor.competitor_monitor import cache_neon_assisted_snapshots
        first = cache_neon_assisted_snapshots(self.db_path, [entry])
        second = cache_neon_assisted_snapshots(self.db_path, [entry])
        self.assertEqual(first, {"imported": 1, "duplicates": 0})
        self.assertEqual(second, {"imported": 0, "duplicates": 1})
        self.assertEqual(len(list_cached_assisted_snapshots(self.db_path)), 1)



    def test_scan_result_exposes_local_and_neon_persistence_status(self):
        target = next(
            row for row in list_query_targets(self.db_path, include_inactive=True)
            if row["search_engine"] == "yandex"
        )
        snapshot = {
            "organic": [{"position": 1, "url": "https://example.ru/", "title": "Example"}],
            "ads": [],
            "checked_at": "2026-12-23T12:00:00Z",
            "warnings": [],
            "raw_result_count": 1,
        }
        saved = {
            "snapshot_id": "test-snapshot",
            "organic_count": 1,
            "ad_count": 0,
            "neon_sync": {"status": "error", "reason": "temporary database error"},
            "neon_run_sync": {"status": "saved"},
        }
        with patch("serp_monitor.serp_providers.fetch_target_serp", return_value=snapshot):
            with patch("serp_monitor.snapshot_store.save_serp_snapshot", return_value=saved):
                with patch("serp_monitor.competitor_monitor.record_competitor_run"):
                    result = scan_competitor_target(
                        self.db_path, target,
                        {"YANDEX_SERP_PROVIDER": "xmlstock"},
                    )
        self.assertTrue(result["local_saved"])
        self.assertEqual(result["neon_sync"]["status"], "error")
        self.assertEqual(result["neon_run_sync"]["status"], "saved")
        self.assertEqual(result["snapshot_id"], "test-snapshot")


    def test_paired_scan_attempts_both_engines_when_one_fails(self):
        targets = list_query_targets(self.db_path, include_inactive=True)
        yandex = next(row for row in targets if row["search_engine"] == "yandex")
        calls = []

        def fake_scan(db_path, target, secrets):
            calls.append(target["search_engine"])
            if target["search_engine"] == "google":
                raise RuntimeError("Google quota unavailable")
            return {"organic_count": 7, "ad_count": 1}

        result = scan_competitor_target_pair(
            self.db_path, yandex, targets, {}, scan_fn=fake_scan
        )
        self.assertEqual(calls, ["google", "yandex"])
        self.assertEqual(result["google"]["status"], "error")
        self.assertEqual(result["yandex"]["status"], "success")
        self.assertEqual(result["yandex"]["result"]["organic_count"], 7)

    def test_paired_scan_preserves_partial_status_and_warnings(self):
        targets = list_query_targets(self.db_path, include_inactive=True)
        yandex = next(row for row in targets if row["search_engine"] == "yandex")
        partial_result = {
            "status": "partial",
            "organic_count": 5,
            "ad_count": 0,
            "warnings": ["Не удалось распознать часть рекламных блоков"],
            "local_saved": True,
            "neon_sync": {"status": "saved"},
            "neon_run_sync": {"status": "saved"},
        }

        result = scan_competitor_target_pair(
            self.db_path, yandex, [yandex], {}, scan_fn=lambda *_: partial_result
        )

        self.assertEqual(result["yandex"]["status"], "partial")
        self.assertEqual(result["yandex"]["scan_status"], "partial")
        self.assertEqual(result["yandex"]["result"]["warnings"], partial_result["warnings"])

    def test_paired_scan_marks_neon_sync_failure_as_partial(self):
        targets = list_query_targets(self.db_path, include_inactive=True)
        yandex = next(row for row in targets if row["search_engine"] == "yandex")
        scan_result = {
            "status": "success",
            "organic_count": 5,
            "ad_count": 0,
            "warnings": [],
            "local_saved": True,
            "neon_sync": {"status": "error", "reason": "temporary database error"},
            "neon_run_sync": {"status": "saved"},
        }

        result = scan_competitor_target_pair(
            self.db_path, yandex, [yandex], {}, scan_fn=lambda *_: scan_result
        )

        self.assertEqual(result["yandex"]["status"], "partial")
        self.assertEqual(result["yandex"]["scan_status"], "success")
        self.assertEqual(result["yandex"]["result"]["neon_sync"]["status"], "error")
        self.assertEqual(
            result["yandex"]["result"]["neon_sync"]["reason"],
            "temporary database error",
        )

    def test_paired_scan_does_not_invent_missing_counterpart(self):
        targets = list_query_targets(self.db_path, include_inactive=True)
        yandex = next(row for row in targets if row["search_engine"] == "yandex")
        calls = []

        def fake_scan(db_path, target, secrets):
            calls.append(target["search_engine"])
            return {"organic_count": 1, "ad_count": 0}

        result = scan_competitor_target_pair(
            self.db_path, yandex, [yandex], {}, scan_fn=fake_scan
        )
        self.assertEqual(calls, ["yandex"])
        self.assertEqual(result["google"]["status"], "missing_target")
        self.assertEqual(result["yandex"]["status"], "success")


if __name__ == "__main__":
    unittest.main()
