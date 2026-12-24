from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from serp_monitor.business_registry import list_business_sites, list_businesses
from serp_monitor.query_registry import list_query_targets, save_position_snapshot
from serp_monitor.scheduler_registry import (
    _registry_payload,
    _sync_action,
    build_scheduler_registry,
    restore_scheduler_registry,
)


class SchedulerRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.source_db = Path(self.temp.name) / "source.sqlite3"
        self.worker_db = Path(self.temp.name) / "worker.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def test_build_registry_includes_active_projects_sites_and_google_yandex_targets(self):
        payload = build_scheduler_registry(self.source_db)

        self.assertEqual(payload["schema_version"], 1)
        self.assertGreaterEqual(len(payload["businesses"]), 1)
        self.assertGreaterEqual(len(payload["sites"]), 1)
        self.assertTrue(payload["targets"])
        self.assertTrue(any(int(row["is_active"]) == 1 for row in payload["targets"]))
        self.assertTrue(any(int(row["is_active"]) == 0 for row in payload["targets"]))
        self.assertEqual(
            {row["search_engine"] for row in payload["targets"]},
            {"google", "yandex"},
        )
        self.assertTrue(payload["assignments"])

    def test_registry_fingerprint_does_not_change_when_only_capture_time_changes(self):
        _, first_hash = _registry_payload(self.source_db)
        _, second_hash = _registry_payload(self.source_db)
        self.assertEqual(first_hash, second_hash)

    def test_restore_recreates_registry_ids_and_site_assignments(self):
        payload = build_scheduler_registry(self.source_db)
        restore_scheduler_registry(payload, self.worker_db)

        source_targets = list_query_targets(self.source_db, include_inactive=False)
        worker_targets = list_query_targets(self.worker_db, include_inactive=False)
        self.assertEqual(
            [(row["target_id"], row["business_slug"], row["keyword"], row["search_engine"])
             for row in source_targets],
            [(row["target_id"], row["business_slug"], row["keyword"], row["search_engine"])
             for row in worker_targets],
        )

        source_sites = list_business_sites(self.source_db)
        worker_sites = list_business_sites(self.worker_db)
        self.assertEqual(
            [(row["site_id"], row["url"]) for row in source_sites],
            [(row["site_id"], row["url"]) for row in worker_sites],
        )
        self.assertEqual(
            [row["slug"] for row in list_businesses(self.source_db)],
            [row["slug"] for row in list_businesses(self.worker_db)],
        )
        target = worker_targets[0]
        save_position_snapshot(
            self.worker_db,
            target_id=int(target["target_id"]),
            position=4,
            source="registry-restore-test",
            result_url="https://example.ru/",
        )
        # A second registry restore must not delete existing SERP history.
        restore_scheduler_registry(payload, self.worker_db)
        conn = sqlite3.connect(self.worker_db)
        try:
            assignments = conn.execute(
                "SELECT COUNT(*) FROM serp_site_query_assignments"
            ).fetchone()[0]
            history_rows = conn.execute(
                "SELECT COUNT(*) FROM serp_position_snapshots"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(assignments, len(payload["assignments"]))
        self.assertEqual(history_rows, 1)

    def test_sync_direction_restores_remote_when_local_state_is_missing(self):
        self.assertEqual(_sync_action(None, "local-default", "remote-existing"), "restore")

    def test_sync_direction_preserves_concurrent_changes(self):
        self.assertEqual(
            _sync_action("last-synced", "local-new", "remote-new"),
            "conflict",
        )

    def test_sync_direction_pushes_local_edits_when_remote_is_unchanged(self):
        self.assertEqual(
            _sync_action("last-synced", "local-new", "last-synced"),
            "push",
        )

    def test_sync_direction_avoids_writes_when_both_sides_match(self):
        self.assertEqual(
            _sync_action("same", "same", "same"),
            "unchanged",
        )

    def test_restore_rejects_unknown_schema_version(self):
        with self.assertRaisesRegex(ValueError, "Версия снимка"):
            restore_scheduler_registry({"schema_version": 999}, self.worker_db)


if __name__ == "__main__":
    unittest.main()
