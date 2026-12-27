from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from serp_monitor.business_registry import list_business_sites, list_businesses
from serp_monitor.query_registry import list_query_targets, save_position_snapshot
from serp_monitor.scheduler import select_active_assigned_targets
from serp_monitor.site_management import ensure_site_management_schema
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
        self.assertTrue(all(int(row["is_active"]) == 1 for row in payload["targets"]))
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
        with sqlite3.connect(self.worker_db) as conn:
            assignments = conn.execute(
                "SELECT COUNT(*) FROM serp_site_query_assignments"
            ).fetchone()[0]
            history_rows = conn.execute(
                "SELECT COUNT(*) FROM serp_position_snapshots"
            ).fetchone()[0]
        self.assertEqual(assignments, len(payload["assignments"]))
        self.assertEqual(history_rows, 1)

    def test_restore_preserves_new_vibe_targets_missing_from_older_neon_snapshot(self):
        payload = build_scheduler_registry(self.source_db)
        vibe_business = next(row for row in payload["businesses"] if row["slug"] == "vibe-coding")
        vibe_site_ids = {
            int(row["site_id"]) for row in payload["sites"]
            if int(row["business_id"]) == int(vibe_business["business_id"])
        }
        vibe_targets = [
            row for row in payload["targets"]
            if int(row["business_id"]) == int(vibe_business["business_id"])
        ]
        self.assertEqual(len(vibe_targets), 12)

        # Simulate the old Neon snapshot: eight legacy Vibe targets occupy IDs
        # that the newer local database now uses for its six approved phrases.
        armavir_targets = [
            row for row in payload["targets"]
            if int(row["business_id"]) != int(vibe_business["business_id"])
        ]
        legacy_targets = []
        for index, engine in enumerate(("yandex", "google") * 4):
            legacy_targets.append({
                **vibe_targets[index],
                "target_id": 13 + index,
                "keyword": f"legacy Vibe keyword {index // 2 + 1}",
                "search_engine": engine,
                "is_active": 0,
            })
        legacy_ids = {int(row["target_id"]) for row in legacy_targets}
        armavir_ids = {int(row["target_id"]) for row in armavir_targets}
        old_payload = {
            **payload,
            "targets": armavir_targets + legacy_targets,
            "common_queries": [
                row for row in payload["common_queries"]
                if int(row["target_id"]) in armavir_ids
            ] + [{"target_id": target_id, "created_at": "2026-12-24T00:00:00+00:00"}
                 for target_id in sorted(legacy_ids)],
            "assignments": [
                row for row in payload["assignments"]
                if int(row["site_id"]) not in vibe_site_ids
            ],
        }

        restore_scheduler_registry(old_payload, self.worker_db)

        restored_vibe = [
            row for row in list_query_targets(
                self.worker_db,
                business_id=int(vibe_business["business_id"]),
                include_inactive=True,
            )
            if row["keyword"] in {
                "Заказать сайт под ключ.",
                "Быстрый сайт на чистом коде.",
                "Генерация видео нейросетью.",
                "Генерация коротких видео.",
                "Заказать монтаж видео.",
                "Автоматизация бизнеса с помощью ИИ.",
            }
        ]
        self.assertEqual(len(restored_vibe), 12)
        self.assertTrue(all(int(row["is_active"]) == 1 for row in restored_vibe))
        with sqlite3.connect(self.worker_db) as conn:
            assignments = conn.execute(
                "SELECT COUNT(*) FROM serp_site_query_assignments WHERE site_id IN (%s)"
                % ",".join("?" for _ in vibe_site_ids),
                tuple(sorted(vibe_site_ids)),
            ).fetchone()[0]
        self.assertEqual(assignments, 12)

    def test_restore_maps_remote_target_ids_to_local_natural_keys(self):
        payload = build_scheduler_registry(self.source_db)
        restore_scheduler_registry(payload, self.worker_db)

        original_ids = [int(row["target_id"]) for row in payload["targets"]]
        self.assertGreaterEqual(len(original_ids), 2)
        # Simulate the same target rows carrying different IDs in Neon and
        # local SQLite. The swapped IDs collide with existing local primary keys.
        swapped = original_ids[1:] + original_ids[:1]
        remote_payload = {
            **payload,
            "targets": [
                {**row, "target_id": swapped[index]}
                for index, row in enumerate(payload["targets"])
            ],
            "common_queries": [
                {**row, "target_id": swapped[original_ids.index(int(row["target_id"]))]}
                for row in payload["common_queries"]
            ],
            "assignments": [
                {**row, "target_id": swapped[original_ids.index(int(row["target_id"]))]}
                for row in payload["assignments"]
            ],
        }

        restore_scheduler_registry(remote_payload, self.worker_db)

        local_targets = list_query_targets(self.worker_db, include_inactive=True)
        self.assertEqual(len(local_targets), len(payload["targets"]))
        source_keys = {
            (
                int(row["business_id"]), row["keyword"], row["location_name"],
                row["country_code"], row["provider_region_id"],
                row["search_engine"], row["language"],
            )
            for row in payload["targets"]
        }
        restored_keys = {
            (
                int(row["business_id"]), row["keyword"], row["location_name"],
                row["country_code"], row["provider_region_id"],
                row["search_engine"], row["language"],
            )
            for row in local_targets
        }
        self.assertEqual(restored_keys, source_keys)
        with sqlite3.connect(self.worker_db) as conn:
            assignment_count = conn.execute(
                "SELECT COUNT(*) FROM serp_site_query_assignments"
            ).fetchone()[0]
            common_count = conn.execute(
                "SELECT COUNT(*) FROM serp_project_common_queries"
            ).fetchone()[0]
        self.assertEqual(assignment_count, len(payload["assignments"]))
        self.assertEqual(common_count, len(payload["common_queries"]))

    def test_worker_filters_targets_using_remapped_local_registry_ids(self):
        remote_payload = build_scheduler_registry(self.source_db)
        ensure_site_management_schema(self.worker_db)
        # Occupy the original local IDs with inactive legacy target keys. The
        # restored remote natural keys will receive different local IDs.
        with sqlite3.connect(self.worker_db) as conn:
            conn.execute(
                "UPDATE serp_query_targets SET keyword='legacy-' || keyword, is_active=0"
            )

        restore_scheduler_registry(remote_payload, self.worker_db)
        incorrectly_filtered = select_active_assigned_targets(remote_payload, self.worker_db)
        local_payload = build_scheduler_registry(self.worker_db)
        correctly_filtered = select_active_assigned_targets(local_payload, self.worker_db)

        active_business_ids = {
            int(row["business_id"]) for row in remote_payload["businesses"]
            if int(row["is_active"]) == 1
        }
        active_site_ids = {
            int(row["site_id"]) for row in remote_payload["sites"]
            if int(row["is_active"]) == 1 and int(row["business_id"]) in active_business_ids
        }
        assigned_remote_target_ids = {
            int(row["target_id"]) for row in remote_payload["assignments"]
            if int(row["site_id"]) in active_site_ids
        }
        remote_slug_by_id = {
            int(row["business_id"]): str(row["slug"])
            for row in remote_payload["businesses"]
        }
        local_slug_by_id = {
            int(row["business_id"]): str(row["slug"])
            for row in local_payload["businesses"]
        }
        expected = {
            (remote_slug_by_id[int(row["business_id"])], row["keyword"], row["search_engine"])
            for row in remote_payload["targets"]
            if int(row["is_active"]) == 1
            and int(row["business_id"]) in active_business_ids
            and int(row["target_id"]) in assigned_remote_target_ids
        }
        actual = {
            (local_slug_by_id[int(row["business_id"])], row["keyword"], row["search_engine"])
            for row in correctly_filtered
        }
        wrong = {
            (local_slug_by_id[int(row["business_id"])], row["keyword"], row["search_engine"])
            for row in incorrectly_filtered
        }
        self.assertTrue(expected.issubset(actual))
        self.assertNotEqual(wrong, expected)
        self.assertFalse(any(keyword.startswith("legacy-") for _, keyword, _ in actual))
        self.assertGreater(len(correctly_filtered), len(incorrectly_filtered))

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
