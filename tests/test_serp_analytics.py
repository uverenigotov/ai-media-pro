"""Unit tests for read-only SERP snapshot analytics."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from serp_monitor import serp_analytics


class SerpAnalyticsTests(unittest.TestCase):
    def test_domain_normalization_and_subdomain_ownership(self):
        self.assertEqual(
            serp_analytics._normalize_domain("https://WWW.Armavirteleremont.ru/path"),
            "armavirteleremont.ru",
        )
        self.assertTrue(
            serp_analytics._matches_domain(
                "blog.armavirteleremont.ru", "armavirteleremont.ru"
            )
        )
        self.assertFalse(
            serp_analytics._matches_domain(
                "notarmavirteleremont.ru", "armavirteleremont.ru"
            )
        )

    def test_registry_includes_inactive_owned_sites(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "registry.sqlite"
            with sqlite3.connect(db_path) as conn:
                conn.execute(
                    "CREATE TABLE serp_business_sites "
                    "(site_id INTEGER PRIMARY KEY, business_id INTEGER, url TEXT, is_active INTEGER)"
                )
                conn.executemany(
                    "INSERT INTO serp_business_sites (site_id,business_id,url,is_active) VALUES (?,?,?,?)",
                    [
                        (1, 7, "https://active.example", 1),
                        (2, 7, "https://paused.example", 0),
                        (3, 8, "https://other-project.example", 1),
                    ],
                )

            sites = serp_analytics.list_all_owned_sites(str(db_path), 7)
            self.assertEqual(
                {site["domain"] for site in sites},
                {"active.example", "paused.example"},
            )
            # Legacy registries without a label column use the URL as a safe label.
            self.assertEqual(
                {site["label"] for site in sites},
                {"https://active.example", "https://paused.example"},
            )

    def test_owned_domain_is_excluded_and_rank_changes_are_separated(self):
        older = {
            "snapshot_id": "old",
            "captured_at": "2026-12-24T10:00:00+00:00",
            "provider": "xmlstock",
            "status": "success",
            "reliability": "provider_measured",
            "search_engine": "yandex",
            "organic_count": 3,
            "ad_count": 0,
            "metadata": {"warnings": []},
            "results": [
                {"result_type": "organic", "domain": "armavirteleremont.ru",
                 "position": 5, "result_url": "https://armavirteleremont.ru/"},
                {"result_type": "organic", "domain": "alpha.example",
                 "position": 2, "result_url": "https://alpha.example/"},
                {"result_type": "organic", "domain": "beta.example",
                 "position": 7, "result_url": "https://beta.example/"},
            ],
        }
        newer = {
            "snapshot_id": "new",
            "captured_at": "2026-12-25T10:00:00+00:00",
            "provider": "xmlstock",
            "status": "success",
            "reliability": "provider_measured",
            "search_engine": "yandex",
            "organic_count": 3,
            "ad_count": 0,
            "metadata": {"warnings": ["ads coverage unknown"]},
            "results": [
                {"result_type": "organic", "domain": "www.armavirteleremont.ru",
                 "position": 11, "result_url": "https://www.armavirteleremont.ru/"},
                {"result_type": "organic", "domain": "alpha.example",
                 "position": 4, "result_url": "https://alpha.example/"},
                {"result_type": "organic", "domain": "gamma.example",
                 "position": 8, "result_url": "https://gamma.example/"},
            ],
        }
        unverified = dict(newer, snapshot_id="assistant", captured_at="2026-12-26",
                         reliability="unverified_assistant_observation")
        failed = dict(newer, snapshot_id="failed", captured_at="2026-12-27",
                      status="error", reliability="provider_measured")
        with patch.object(
            serp_analytics, "list_all_owned_sites",
            return_value=[{"site_id": 11, "url": "https://armavirteleremont.ru",
                           "domain": "armavirteleremont.ru"}],
        ), patch.object(
            serp_analytics, "list_serp_snapshots",
            return_value=[failed, newer, unverified, older],
        ):
            result = serp_analytics.analyze_target_snapshots(
                "/tmp/unused.sqlite", {"target_id": 4, "business_id": 2}
            )

        self.assertEqual(result["provider_measured_snapshots"], 2)
        self.assertEqual(result["excluded_unusable_snapshots"], 1)
        self.assertEqual(len(result["comparisons"]), 1)
        comparison = result["comparisons"][0]
        self.assertEqual(comparison["owned_sites"][0]["movement"], "down")
        self.assertEqual(comparison["owned_sites"][0]["top10_status"], "left_top10")
        self.assertEqual(len(comparison["owned_sites_left_top10"]), 1)
        changes = {row["domain"]: row for row in comparison["competitors"]}
        self.assertNotIn("armavirteleremont.ru", changes)
        self.assertEqual(changes["alpha.example"]["movement"], "down")
        self.assertEqual(changes["beta.example"]["movement"], "lost")
        self.assertEqual(changes["gamma.example"]["movement"], "new")
        self.assertEqual(comparison["coverage"]["ads_completeness"], "unknown")
        self.assertEqual(result["serp_requests_made"], 0)
        classified = result["event_classification"]
        self.assertTrue(any(x["event_type"] == "competitor_disappeared" and x["is_factual"] for x in classified["factual_changes"]))
        self.assertTrue(any(x["event_type"] == "owned_site_left_top10" for x in classified["factual_changes"]))
        self.assertEqual(classified["collection_issues"], [])


    def test_partial_capture_is_not_used_to_infer_competitor_loss(self):
        older = {
            "snapshot_id": "complete-old", "captured_at": "2026-12-24T10:00:00+00:00",
            "provider": "xmlstock", "status": "success", "reliability": "provider_measured",
            "search_engine": "yandex", "organic_count": 10, "ad_count": 0,
            "metadata": {"warnings": []},
            "results": [
                {"result_type": "organic", "domain": "owned.example", "position": 2,
                 "result_url": "https://owned.example/"},
                {"result_type": "organic", "domain": "competitor.example", "position": 4,
                 "result_url": "https://competitor.example/"},
            ],
        }
        partial = {
            "snapshot_id": "partial-new", "captured_at": "2026-12-25T10:00:00+00:00",
            "provider": "xmlstock", "status": "partial", "reliability": "provider_measured",
            "search_engine": "yandex", "organic_count": 1, "ad_count": 0,
            "metadata": {"warnings": ["provider response truncated"]},
            "results": [
                {"result_type": "organic", "domain": "owned.example", "position": 3,
                 "result_url": "https://owned.example/"},
            ],
        }
        with patch.object(
            serp_analytics, "list_all_owned_sites",
            return_value=[{"site_id": 1, "url": "https://owned.example",
                           "domain": "owned.example"}],
        ), patch.object(
            serp_analytics, "list_serp_snapshots", return_value=[partial, older],
        ), patch.object(
            serp_analytics, "list_serp_run_journal",
            return_value=[
                {"status": "partial", "provider": "xmlstock"},
                {"status": "error", "provider": "xmlstock", "error_type": "TimeoutError",
                 "error_message": "provider timeout", "finished_at": "2026-12-25T11:00:00Z"},
            ],
        ):
            result = serp_analytics.analyze_target_snapshots(
                "/tmp/unused.sqlite", {"target_id": 9, "business_id": 2}
            )

        self.assertEqual(result["provider_measured_snapshots"], 1)
        self.assertEqual(result["excluded_partial_snapshots"], 1)
        self.assertEqual(result["comparisons"], [])
        self.assertEqual(result["collection_diagnostics"]["partial"], 1)
        self.assertEqual(result["collection_diagnostics"]["error"], 1)
        self.assertEqual(result["collection_diagnostics"]["latest_error"]["error_type"], "TimeoutError")
        self.assertEqual(result["data_quality"]["partial_snapshots_used_for_rank_comparison"], 0)
        classified = result["event_classification"]
        self.assertEqual(classified["factual_changes"], [])
        self.assertEqual(
            {x["event_type"] for x in classified["collection_issues"]},
            {"incomplete_collection", "collection_error"},
        )
        self.assertEqual(classified["summary"]["factual_change_count"], 0)
        self.assertEqual(classified["summary"]["collection_issue_count"], 2)


if __name__ == "__main__":
    unittest.main()
