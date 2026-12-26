from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from serp_monitor.business_registry import list_businesses, list_business_sites
from serp_monitor.query_audit import audit_query_registry
from serp_monitor.query_registry import list_query_targets, set_query_target_active
from serp_monitor.site_management import ensure_site_management_schema
from serp_monitor.snapshot_store import ensure_serp_snapshot_schema


class ZmeelovQueryAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "zmeelov.sqlite3"
        ensure_site_management_schema(self.db_path)
        self.businesses = list_businesses(self.db_path, include_inactive=False)
        self.targets = list_query_targets(self.db_path, include_inactive=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    def business_id(self, slug: str) -> int:
        return int(next(row["business_id"] for row in self.businesses if row["slug"] == slug))

    def test_missing_site_assignment_registry_is_reported(self):
        fresh_path = Path(self.temp_dir.name) / "query-only.sqlite3"
        from serp_monitor.query_registry import ensure_query_schema
        ensure_query_schema(fresh_path)
        report = audit_query_registry(fresh_path)
        self.assertTrue(any(
            item["code"] == "site_assignment_registry_unavailable"
            for item in report["issues"]
        ))

    def test_seeded_targets_have_engine_pairs_and_active_site_assignments(self):
        report = audit_query_registry(self.db_path)
        self.assertEqual(report["summary"]["businesses"], 2)
        self.assertEqual(report["summary"]["active_targets"], 24)
        self.assertEqual(report["summary"]["critical_issues"], 0)
        self.assertFalse(any(
            item["code"] in {"missing_active_engine_counterpart", "active_target_without_active_site"}
            for item in report["issues"]
        ))

    def test_empty_assignment_table_flags_active_targets_as_unassigned(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM serp_site_query_assignments")
        report = audit_query_registry(self.db_path)
        self.assertEqual(report["summary"]["active_targets"], 24)
        self.assertEqual(
            sum(1 for item in report["issues"] if item["code"] == "active_target_without_active_site"),
            24,
        )

    def test_detects_missing_active_search_engine_counterpart(self):
        target = next(row for row in self.targets if row["business_slug"] == "armavirtele-remont" and row["search_engine"] == "google")
        counterpart = next(
            row for row in self.targets
            if row["business_id"] == target["business_id"]
            and row["keyword"].casefold() == target["keyword"].casefold()
            and row["location_name"] == target["location_name"]
            and row["search_engine"] == "yandex"
        )
        set_query_target_active(self.db_path, int(counterpart["target_id"]), False)
        report = audit_query_registry(self.db_path)
        self.assertTrue(any(
            item["code"] == "missing_active_engine_counterpart"
            and item["target_id"] == int(target["target_id"])
            for item in report["issues"]
        ))

    def test_detects_cross_project_site_assignment(self):
        target = next(row for row in self.targets if row["business_slug"] == "vibe-coding" and row["is_active"])
        armavir_site = next(
            row for row in list_business_sites(self.db_path, include_inactive=False)
            if row["business_slug"] == "armavirtele-remont"
        )
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO serp_site_query_assignments
                    (site_id, target_id, assignment_scope)
                VALUES (?, ?, 'site_specific')
                """,
                (int(armavir_site["site_id"]), int(target["target_id"])),
            )
        report = audit_query_registry(self.db_path)
        self.assertTrue(any(
            item["severity"] == "critical"
            and item["code"] == "cross_project_assignment"
            and item["target_id"] == int(target["target_id"])
            for item in report["issues"]
        ))

    def test_distinguishes_assisted_observation_from_provider_measured_success(self):
        target = next(row for row in self.targets if row["is_active"])
        ensure_serp_snapshot_schema(self.db_path)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO serp_run_journal
                    (run_key, target_id, provider, status, started_at, finished_at,
                     query_text, location_name, country_code, search_engine)
                VALUES ('assisted-run', ?, 'chatgpt_assisted', 'partial',
                        '2026-12-26T10:00:00Z', '2026-12-26T10:00:00Z',
                        ?, ?, ?, ?)
                """,
                (
                    int(target["target_id"]), target["keyword"], target["location_name"],
                    target["country_code"], target["search_engine"],
                ),
            )
        report = audit_query_registry(self.db_path)
        audited = next(row for row in report["targets"] if row["target_id"] == int(target["target_id"]))
        self.assertEqual(audited["collection_status"], "assisted_only")
        self.assertFalse(audited["measured_success_exists"])

    def test_flags_search_goals_with_stale_measured_history(self):
        target = next(row for row in self.targets if row["is_active"])
        ensure_serp_snapshot_schema(self.db_path)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO serp_run_journal
                    (run_key, target_id, provider, status, started_at, finished_at,
                     query_text, location_name, country_code, search_engine)
                VALUES ('stale-measured-run', ?, 'xmlstock_yandex', 'success',
                        '2026-12-01T10:00:00Z', '2026-12-01T10:00:10Z',
                        ?, ?, ?, ?)
                """,
                (
                    int(target["target_id"]), target["keyword"], target["location_name"],
                    target["country_code"], target["search_engine"],
                ),
            )
        report = audit_query_registry(self.db_path, stale_after_hours=24)
        self.assertTrue(any(
            item["code"] == "stale_measured_collection"
            and item["target_id"] == int(target["target_id"])
            for item in report["issues"]
        ))

    def test_provider_measured_success_is_counted_separately(self):
        target = next(row for row in self.targets if row["is_active"])
        ensure_serp_snapshot_schema(self.db_path)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO serp_run_journal
                    (run_key, target_id, provider, status, started_at, finished_at,
                     query_text, location_name, country_code, search_engine)
                VALUES ('measured-run', ?, 'xmlstock_yandex', 'success',
                        '2026-12-26T11:00:00Z', '2026-12-26T11:00:10Z',
                        ?, ?, ?, ?)
                """,
                (
                    int(target["target_id"]), target["keyword"], target["location_name"],
                    target["country_code"], target["search_engine"],
                ),
            )
        report = audit_query_registry(self.db_path)
        audited = next(row for row in report["targets"] if row["target_id"] == int(target["target_id"]))
        self.assertTrue(audited["measured_success_exists"])
        self.assertEqual(audited["collection_status"], "success")


if __name__ == "__main__":
    unittest.main()
