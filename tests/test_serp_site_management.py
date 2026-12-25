from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from serp_monitor.business_registry import (
    add_business_site,
    list_business_sites,
    list_businesses,
    save_business,
)
from serp_monitor.query_registry import list_query_targets
from serp_monitor.site_management import (
    connect_additional_site,
    clone_site_settings,
    ensure_site_management_schema,
    list_site_query_assignments,
    set_site_active,
)
from serp_monitor.snapshot_store import _connect, _owned_sites


class ZmeelovSiteManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "serp_monitor.sqlite3"
        ensure_site_management_schema(self.db)
        self.business_id = next(
            row["business_id"] for row in list_businesses(self.db)
            if row["slug"] == "armavirtele-remont"
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_counterpart_lookup_never_reuses_another_projects_target(self):
        from serp_monitor.query_registry import save_query_target
        from serp_monitor.site_management import sync_project_common_targets

        other_business_id = save_business(
            self.db,
            name="Другой проект",
            website="https://other-project.example/",
            category="Тест",
            region="Армавир",
        )
        other_yandex_id = save_query_target(
            self.db,
            business_id=int(other_business_id),
            keyword="совпадающий запрос",
            location_name="Армавир",
            country_code="RU",
            search_engine="yandex",
            project_common=True,
        )
        current_google_id = save_query_target(
            self.db,
            business_id=self.business_id,
            keyword="совпадающий запрос",
            location_name="Армавир",
            country_code="RU",
            search_engine="google",
            project_common=True,
        )

        sync_project_common_targets(self.db, self.business_id)

        current_targets = list_query_targets(
            self.db, business_id=self.business_id, include_inactive=True
        )
        current_pairs = [
            row for row in current_targets
            if row["keyword"] == "совпадающий запрос"
        ]
        self.assertEqual({row["search_engine"] for row in current_pairs}, {"google", "yandex"})
        self.assertNotIn(other_yandex_id, {row["target_id"] for row in current_pairs})
        self.assertIn(current_google_id, {row["target_id"] for row in current_pairs})

        other_targets = list_query_targets(
            self.db, business_id=int(other_business_id), include_inactive=True
        )
        preserved_other_target = next(
            row for row in other_targets if row["target_id"] == other_yandex_id
        )
        self.assertEqual(preserved_other_target["business_id"], other_business_id)
        self.assertEqual(preserved_other_target["search_engine"], "yandex")
        self.assertTrue(preserved_other_target["is_active"])

    def test_new_project_starts_with_only_its_primary_website(self):
        business_id = save_business(
            self.db,
            name="Новый тестовый проект",
            website="https://new-project.example/",
            category="Тест",
            region="Россия",
        )
        sites = list_business_sites(
            self.db, int(business_id), include_inactive=True
        )
        self.assertEqual(len(sites), 1)
        self.assertEqual(sites[0]["is_primary"], 1)

    def test_existing_additional_site_is_preserved_by_site_migration(self):
        legacy_site_id = add_business_site(
            self.db,
            business_id=self.business_id,
            url="https://legacy-extra.example/",
            label="Ранее подключённый сайт",
        )
        ensure_site_management_schema(self.db)
        site_ids = {
            row["site_id"] for row in list_business_sites(
                self.db, self.business_id, include_inactive=True
            )
        }
        self.assertIn(legacy_site_id, site_ids)

    def test_pairing_case_variants_does_not_rewrite_unique_target_keys(self):
        from serp_monitor.query_registry import save_query_target
        from serp_monitor.site_management import sync_project_common_targets

        # The Yandex target is inserted first. The first case-insensitive Google
        # counterpart is a differently cased legacy row; an exact-case Google
        # row also exists later. Pairing must not rename the legacy row into a
        # duplicate of the exact-case row.
        save_query_target(
            self.db,
            business_id=self.business_id,
            keyword="Регистр Тест",
            location_name="Армавир",
            country_code="RU",
            search_engine="yandex",
            project_common=True,
        )
        save_query_target(
            self.db,
            business_id=self.business_id,
            keyword="регистр тест",
            location_name="Армавир",
            country_code="RU",
            search_engine="google",
            project_common=True,
        )
        save_query_target(
            self.db,
            business_id=self.business_id,
            keyword="Регистр Тест",
            location_name="Армавир",
            country_code="RU",
            search_engine="google",
            project_common=True,
        )

        sync_project_common_targets(self.db, self.business_id)

        variants = [
            row for row in list_query_targets(
                self.db, business_id=self.business_id, include_inactive=True
            )
            if row["keyword"].casefold() == "регистр тест"
            and row["location_name"] == "Армавир"
        ]
        self.assertEqual(len(variants), 3)
        self.assertEqual(
            {(row["keyword"], row["search_engine"]) for row in variants},
            {
                ("Регистр Тест", "yandex"),
                ("регистр тест", "google"),
                ("Регистр Тест", "google"),
            },
        )

    def test_unpaired_legacy_project_query_gets_missing_search_engine_target(self):
        targets = [
            row for row in list_query_targets(self.db, business_id=self.business_id)
            if row["keyword"] == "ремонт телевизора в Армавире"
        ]
        self.assertEqual({row["search_engine"] for row in targets}, {"google", "yandex"})
        self.assertTrue(all(row["is_active"] for row in targets))

    def test_existing_active_project_targets_are_migrated_as_common(self):
        sites = list_business_sites(self.db, self.business_id)
        active_targets = [
            row for row in list_query_targets(self.db, business_id=self.business_id)
            if row["is_active"]
        ]
        self.assertTrue(sites)
        for site in sites:
            assignments = list_site_query_assignments(self.db, site["site_id"])
            common_ids = {
                row["target_id"] for row in assignments
                if row["assignment_scope"] == "project_common"
            }
            self.assertEqual(common_ids, {row["target_id"] for row in active_targets})

    def test_connect_additional_site_creates_google_and_yandex_individual_targets(self):
        result = connect_additional_site(
            self.db,
            business_id=self.business_id,
            url="https://extra.example.ru/",
            label="Дополнительный сайт",
            region="Армавир",
            include_project_common=True,
            individual_queries=["ремонт телевизоров на дому"],
            search_engines=("google", "yandex"),
        )
        assignments = list_site_query_assignments(self.db, result["site_id"])
        individual = [
            row for row in assignments
            if row["assignment_scope"] == "site_specific"
        ]
        common = [
            row for row in assignments
            if row["assignment_scope"] == "project_common"
        ]
        self.assertEqual({row["search_engine"] for row in individual}, {"google", "yandex"})
        self.assertEqual({row["keyword"] for row in individual}, {"ремонт телевизоров на дому"})
        self.assertTrue(common)
        self.assertEqual(result["individual_targets"], 2)
        self.assertEqual(result["common_targets"], len(common))

    def test_site_can_use_only_its_individual_queries(self):
        result = connect_additional_site(
            self.db,
            business_id=self.business_id,
            url="https://individual.example.ru/",
            label="Индивидуальный сайт",
            region="Армавир",
            include_project_common=False,
            individual_queries=["ремонт матриц телевизоров"],
            search_engines=("google", "yandex"),
        )
        assignments = list_site_query_assignments(self.db, result["site_id"])
        individual = [row for row in assignments if row["assignment_scope"] == "site_specific"]
        self.assertEqual(len(individual), 2)
        self.assertEqual({row["search_engine"] for row in individual}, {"google", "yandex"})
        self.assertEqual({row["keyword"] for row in individual}, {"ремонт матриц телевизоров"})

    def test_duplicate_site_and_target_do_not_create_duplicate_assignments(self):
        kwargs = dict(
            business_id=self.business_id,
            url="https://duplicate.example.ru/",
            label="Один сайт",
            region="Армавир",
            include_project_common=False,
            individual_queries=["ремонт телевизоров"],
            search_engines=("google", "yandex"),
        )
        first = connect_additional_site(self.db, **kwargs)
        second = connect_additional_site(self.db, **kwargs)
        self.assertEqual(first["site_id"], second["site_id"])
        assignments = list_site_query_assignments(self.db, first["site_id"])
        self.assertEqual(len(assignments), 2)
        self.assertEqual(len({row["target_id"] for row in assignments}), 2)

    def test_clone_copies_common_preference_and_individual_queries(self):
        source = connect_additional_site(
            self.db,
            business_id=self.business_id,
            url="https://source.example.ru/",
            label="Исходный сайт",
            region="Армавир",
            include_project_common=False,
            individual_queries=["ремонт телевизоров на дому"],
            search_engines=("google", "yandex"),
        )
        destination_id = add_business_site(
            self.db,
            business_id=self.business_id,
            url="https://clone.example.ru/",
            label="Клон сайта",
        )
        copied = clone_site_settings(
            self.db,
            source_site_id=source["site_id"],
            destination_site_id=destination_id,
        )
        source_assignments = list_site_query_assignments(self.db, source["site_id"])
        clone_assignments = list_site_query_assignments(self.db, destination_id)
        self.assertEqual(copied, 2)
        self.assertEqual(
            {(row["target_id"], row["assignment_scope"]) for row in source_assignments},
            {(row["target_id"], row["assignment_scope"]) for row in clone_assignments},
        )

    def test_new_project_common_query_is_synced_to_sites_that_opted_in(self):
        from serp_monitor.query_registry import save_query_target
        from serp_monitor.site_management import sync_project_common_targets

        site = connect_additional_site(
            self.db,
            business_id=self.business_id,
            url="https://common-sync.example.ru/",
            label="Общие запросы",
            region="Армавир",
            include_project_common=True,
        )
        target_id = save_query_target(
            self.db,
            business_id=self.business_id,
            keyword="новый общий запрос",
            location_name="Армавир",
            country_code="RU",
            search_engine="google",
        )
        sync_project_common_targets(self.db, self.business_id)
        assignments = list_site_query_assignments(self.db, site["site_id"])
        common_assignments = [
            row for row in assignments if row["assignment_scope"] == "project_common"
        ]
        self.assertIn(target_id, {row["target_id"] for row in common_assignments})
        self.assertEqual(
            {row["search_engine"] for row in common_assignments
             if row["keyword"] == "новый общий запрос"},
            {"google", "yandex"},
        )

    def test_common_queries_never_cross_project_boundaries(self):
        vibe_id = next(
            row["business_id"] for row in list_businesses(self.db)
            if row["slug"] == "vibe-coding"
        )
        from serp_monitor.query_registry import save_query_target
        vibe_target_id = save_query_target(
            self.db,
            business_id=vibe_id,
            keyword="новый запрос Vibe",
            location_name="Россия",
            country_code="RU",
            search_engine="google",
        )
        vibe_site = connect_additional_site(
            self.db,
            business_id=vibe_id,
            url="https://vibe-extra.example/",
            label="Дополнительный Vibe Coding",
            region="Россия",
            include_project_common=True,
        )
        armavir_target_id = next(
            row["target_id"] for row in list_query_targets(
                self.db, business_id=self.business_id
            ) if row["is_active"]
        )
        vibe_assignments = list_site_query_assignments(self.db, vibe_site["site_id"])
        vibe_target_ids = {row["target_id"] for row in vibe_assignments}
        self.assertIn(vibe_target_id, vibe_target_ids)
        self.assertNotIn(armavir_target_id, vibe_target_ids)
        self.assertTrue(all(
            row["location_name"] == "Россия" for row in vibe_assignments
        ))

    def test_pausing_site_preserves_assignments_but_excludes_it_from_site_observations(self):
        site = connect_additional_site(
            self.db,
            business_id=self.business_id,
            url="https://pause.example.ru/",
            label="Приостанавливаемый сайт",
            region="Армавир",
            include_project_common=True,
        )
        target = next(
            row for row in list_query_targets(self.db, business_id=self.business_id)
            if row["search_engine"] == "google" and row["is_active"]
        )
        with _connect(self.db) as conn:
            before = _owned_sites(conn, self.business_id, target["target_id"])
        self.assertIn(site["site_id"], {row["site_id"] for row in before})

        set_site_active(self.db, site["site_id"], False)
        with _connect(self.db) as conn:
            after = _owned_sites(conn, self.business_id, target["target_id"])
        self.assertNotIn(site["site_id"], {row["site_id"] for row in after})
        self.assertTrue(list_site_query_assignments(self.db, site["site_id"]))
        paused = next(
            row for row in list_business_sites(
                self.db, self.business_id, include_inactive=True
            ) if row["site_id"] == site["site_id"]
        )
        self.assertEqual(paused["is_active"], 0)


if __name__ == "__main__":
    unittest.main()
