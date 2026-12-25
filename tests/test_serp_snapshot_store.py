from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from serp_monitor.competitor_monitor import (
    ensure_competitor_schema, scan_competitor_target, list_competitor_observations,
    import_chatgpt_snapshot,
)
from serp_monitor.query_registry import list_query_targets, list_position_history
from serp_monitor.business_registry import add_business_site
from serp_monitor.site_management import (\n    ensure_site_management_schema, register_owned_domain, list_site_query_assignments,\n)
from serp_monitor.snapshot_store import (
    list_all_owned_sites, list_owned_site_observations, list_serp_run_journal,
    list_serp_snapshots,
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

    def test_import_accepts_json_surrounded_by_assistant_text_and_markdown(self):
        payload = (
            "Готово, вот снимок выдачи:\n"
            "```json\n"
            + __import__("json").dumps({
                "query": self.target["keyword"],
                "location": self.target["location_name"],
                "country_code": self.target["country_code"],
                "search_engine": self.target["search_engine"],
                "checked_at": "2026-12-22T21:15:00Z",
                "organic": [{"position": 1, "url": "https://wrapped.example/"}],
                "ads": [],
            }, ensure_ascii=False)
            + "\n```\nСнимок подготовлен для импорта."
        )
        result = import_chatgpt_snapshot(self.db, self.target, payload)
        self.assertEqual(result["organic_count"], 1)
        self.assertTrue(result["local_saved"])

    def test_import_reports_neon_sync_failure_without_losing_local_snapshot(self):
        with patch("serp_monitor.neon_history.mirror_snapshot",
                   return_value={"status": "error", "reason": "snapshot write failed"}), \
             patch("serp_monitor.neon_history.mirror_run",
                   return_value={"status": "error", "reason": "run write failed"}):
            result = import_chatgpt_snapshot(
                self.db, self.target, {
                    "query": self.target["keyword"],
                    "location": self.target["location_name"],
                    "country_code": self.target["country_code"],
                    "search_engine": self.target["search_engine"],
                    "organic": [{"position": 1, "url": "https://local-fallback.example/"}],
                    "ads": [],
                }
            )
        self.assertTrue(result["local_saved"])
        self.assertEqual(result["neon_sync"]["status"], "error")
        self.assertEqual(len(list_serp_snapshots(self.db, self.target["target_id"])), 1)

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

    def test_assisted_import_classifies_all_project_sites_as_owned(self):
        # Every site registered to this business remains company-owned even when
        # it has not been assigned to this particular search query.
        ensure_site_management_schema(self.db)
        business_id = int(self.target["business_id"])
        add_business_site(
            self.db,
            business_id=business_id,
            url="https://unassigned-project-site.example/",
            label="Unassigned project site",
        )
        registered_sites = list_all_owned_sites(self.db, business_id)
        unassigned_site = next(
            site for site in registered_sites
            if site["domain"] == "unassigned-project-site.example"
        )
        self.assertEqual(unassigned_site["label"], "Unassigned project site")
        payload = {
            "query": self.target["keyword"],
            "location": self.target["location_name"],
            "country_code": self.target["country_code"],
            "search_engine": self.target["search_engine"],
            "organic": [
                {"position": 1, "url": "https://unassigned-project-site.example/"},
                {"position": 2, "url": "https://external-competitor.example/"},
            ],
            "ads": [],
        }
        result = import_chatgpt_snapshot(self.db, self.target, payload)
        self.assertTrue(result["local_saved"])
        competitors = list_competitor_observations(self.db, target_id=self.target["target_id"])
        self.assertEqual(
            {row["canonical_domain"] for row in competitors},
            {"external-competitor.example"},
        )
        snapshots = list_serp_snapshots(self.db, self.target["target_id"])
        self.assertEqual(len(snapshots), 1)
        unassigned = next(
            row for row in snapshots[0]["results"]
            if row["domain"] == "unassigned-project-site.example"
        )
        self.assertTrue(unassigned["is_owned"])
        self.assertIsNotNone(unassigned["site_id"])

    def test_manual_owned_domain_is_registered_without_monitoring_or_provider_calls(self):
        ensure_site_management_schema(self.db)
        targets_before = list_query_targets(self.db, include_inactive=True)
        with patch("serp_monitor.serp_providers.fetch_target_serp") as provider:
            site_id = register_owned_domain(
                self.db,
                business_id=int(self.target["business_id"]),
                url="https://paused-owned-domain.example/",
                label="Старый собственный сайт",
            )
        provider.assert_not_called()
        targets_after = list_query_targets(self.db, include_inactive=True)
        self.assertEqual(len(targets_after), len(targets_before))
        self.assertEqual(list_site_query_assignments(self.db, site_id), [])
        registered = next(
            site for site in list_all_owned_sites(self.db, int(self.target["business_id"]))
            if site["site_id"] == site_id
        )
        self.assertEqual(registered["domain"], "paused-owned-domain.example")
        self.assertEqual(registered["label"], "Старый собственный сайт")
        with __import__("sqlite3").connect(self.db) as conn:
            active = conn.execute(
                "SELECT is_active FROM serp_business_sites WHERE site_id=?", (site_id,)
            ).fetchone()[0]
        self.assertEqual(active, 0)

    @patch("serp_monitor.serp_providers.fetch_target_serp")
    def test_manually_registered_paused_domain_is_not_counted_as_competitor(self, mocked):
        ensure_site_management_schema(self.db)
        site_id = register_owned_domain(
            self.db,
            business_id=int(self.target["business_id"]),
            url="https://manual-owned-domain.example/",
            label="Собственный домен без мониторинга",
        )
        mocked.return_value = {
            "provider": "serpapi_google", "http_status": 200,
            "checked_at": "2026-12-25T18:00:00Z",
            "organic": [
                {"position": 1, "url": "https://manual-owned-domain.example/"},
                {"position": 2, "url": "https://organic-competitor.example/"},
            ],
            "ads": [
                {"position": 1, "url": "https://manual-owned-domain.example/"},
                {"position": 2, "url": "https://advertising-competitor.example/"},
            ],
            "raw_result_count": 4, "warnings": [],
        }
        with (
            patch("serp_monitor.neon_history.mirror_snapshot",
                  return_value={"status": "not_configured"}),
            patch("serp_monitor.neon_history.mirror_run",
                  return_value={"status": "not_configured"}),
        ):
            result = scan_competitor_target(self.db, self.target, {})
        self.assertEqual(result["status"], "success")
        self.assertEqual(mocked.call_count, 1)
        snapshots = list_serp_snapshots(self.db, self.target["target_id"])
        own_rows = [
            row for row in snapshots[0]["results"]
            if row["domain"] == "manual-owned-domain.example"
        ]
        self.assertEqual(len(own_rows), 2)
        self.assertTrue(all(row["is_owned"] for row in own_rows))
        self.assertTrue(all(row["site_id"] == site_id for row in own_rows))
        competitors = list_competitor_observations(self.db, target_id=self.target["target_id"])
        self.assertEqual(
            {row["canonical_domain"] for row in competitors},
            {"organic-competitor.example", "advertising-competitor.example"},
        )
        # The ownership declaration alone must not create measured owned positions.
        self.assertEqual(
            [row for row in list_owned_site_observations(self.db) if row["site_id"] == site_id],
            [],
        )

    def test_chatgpt_snapshot_is_stored_as_unverified_and_not_measured_position(self):
        payload = {
            "query": self.target["keyword"],
            "location": self.target["location_name"],
            "country_code": self.target["country_code"],
            "search_engine": self.target["search_engine"],
            "checked_at": "2026-12-22T21:00:00Z",
            "organic": [
                {"position": 1, "url": "https://assistant-observation.example/",
                 "title": "Вспомогательное наблюдение"},
                {"position": 2, "url": "https://armavirteleremont.github.io/remontledtv/",
                 "title": "Собственный сайт — GPT наблюдение"},
            ],
            "ads": [],
        }
        result = import_chatgpt_snapshot(self.db, self.target, payload)
        self.assertEqual(result["status"], "partial")
        self.assertTrue(result["local_saved"])
        self.assertEqual(result["neon_sync"]["status"], "not_configured")
        self.assertTrue(result["snapshot_id"])
        snapshots = list_serp_snapshots(self.db, self.target["target_id"])
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0]["reliability"], "unverified_assistant_observation")
        self.assertEqual(len(snapshots[0]["results"]), 2)
        owned = [row for row in snapshots[0]["results"] if row["is_owned"]]
        self.assertEqual(len(owned), 1)
        self.assertEqual(owned[0]["result_url"],
                         "https://armavirteleremont.github.io/remontledtv/")
        competitors = list_competitor_observations(self.db, target_id=self.target["target_id"])
        self.assertEqual([row["canonical_domain"] for row in competitors],
                         ["assistant-observation.example"])
        self.assertEqual(list_position_history(self.db, self.target["target_id"]), [])
        journal = list_serp_run_journal(self.db, self.target["target_id"])
        self.assertEqual(journal[0]["status"], "partial")
        self.assertEqual(journal[0]["provider"], "chatgpt_assisted")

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
