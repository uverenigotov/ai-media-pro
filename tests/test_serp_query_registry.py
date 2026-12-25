from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from serp_monitor.business_registry import list_businesses
from serp_monitor.query_registry import (
    ensure_query_schema,
    list_position_history,
    list_query_targets,
    save_position_snapshot,
    save_query_target,
    set_query_target_active,
)


class ZmeelovQueryRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "data" / "serp_monitor.sqlite3"
        ensure_query_schema(self.db_path)

    def tearDown(self):
        self.temp.cleanup()

    def business_id(self, slug):
        return next(row["business_id"] for row in list_businesses(self.db_path) if row["slug"] == slug)

    def test_seeds_google_and_yandex_targets_for_both_projects_without_duplicates(self):
        targets = list_query_targets(self.db_path)
        armavir = [row for row in targets if row["business_slug"] == "armavirtele-remont"]
        vibe = [row for row in targets if row["business_slug"] == "vibe-coding"]
        armavir_yandex = {row["keyword"] for row in armavir if row["search_engine"] == "yandex"}
        armavir_google = {row["keyword"] for row in armavir if row["search_engine"] == "google"}
        self.assertEqual(len(armavir_yandex), 6)
        self.assertEqual(len(armavir_google), 6)
        self.assertTrue(armavir_yandex.issubset(armavir_google))
        self.assertIn("ремонт телевизора в Армавире", armavir_google)
        replacement_phrase = "ремонт подсветки телевизора в Армавире"
        self.assertIn(replacement_phrase, armavir_yandex)
        self.assertIn(replacement_phrase, armavir_google)
        self.assertNotIn("ремонт телевизоров на дому Армавир", armavir_yandex)
        self.assertNotIn("ремонт телевизоров на дому Армавир", armavir_google)
        self.assertTrue(all(row["location_name"] == "Армавир" and row["country_code"] == "RU" for row in armavir))
        self.assertTrue(all(row["is_active"] == 1 for row in armavir))
        vibe_yandex = {row["keyword"] for row in vibe if row["search_engine"] == "yandex"}
        vibe_google = {row["keyword"] for row in vibe if row["search_engine"] == "google"}
        self.assertEqual(len(vibe_yandex), 6)
        expected_vibe = {
            "Заказать сайт под ключ.",
            "Быстрый сайт на чистом коде.",
            "Генерация видео нейросетью.",
            "Генерация коротких видео.",
            "Заказать монтаж видео.",
            "Автоматизация бизнеса с помощью ИИ.",
        }
        self.assertEqual(vibe_yandex, expected_vibe)
        self.assertEqual(vibe_google, expected_vibe)
        self.assertTrue(all(row["location_name"] == "Россия" and row["country_code"] == "RU" and row["is_active"] == 1 for row in vibe))
        ensure_query_schema(self.db_path)
        self.assertEqual(len(list_query_targets(self.db_path)), 24)

    def test_armavir_phrase_replacement_deactivates_legacy_and_keeps_history(self):
        new_phrase = "ремонт подсветки телевизора в Армавире"
        legacy_phrases = (
            "ремонт телевизоров на дому Армавир",
            "Армавир телеремонт, всё, что нужно для ремонта LED телевизоров",
        )
        business_id = self.business_id("armavirtele-remont")
        legacy_ids = {}
        history_ids = []
        for phrase in legacy_phrases:
            for engine in ("yandex", "google"):
                target_id = save_query_target(
                    self.db_path,
                    business_id=business_id,
                    keyword=phrase,
                    location_name="Армавир",
                    country_code="RU",
                    search_engine=engine,
                    is_active=True,
                    project_common=True,
                )
                legacy_ids[(phrase, engine)] = target_id
                if (phrase, engine) in {
                    (legacy_phrases[0], "yandex"),
                    (legacy_phrases[1], "google"),
                }:
                    history_ids.append(save_position_snapshot(
                        self.db_path,
                        target_id=target_id,
                        position=5,
                        source="migration-test",
                    ))

        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "DELETE FROM serp_query_registry_migrations WHERE migration_key=?",
                ("replace_armavir_backlight_target_v2",),
            )

        ensure_query_schema(self.db_path)
        refreshed = list_query_targets(self.db_path, include_inactive=True)
        new_targets = [
            row for row in refreshed
            if row["business_slug"] == "armavirtele-remont"
            and row["keyword"] == new_phrase
        ]
        self.assertEqual({row["search_engine"] for row in new_targets}, {"yandex", "google"})
        self.assertTrue(all(row["is_active"] == 1 for row in new_targets))
        self.assertTrue(all(
            row["target_id"] not in set(legacy_ids.values())
            for row in new_targets
        ))
        for row in refreshed:
            if row["target_id"] in set(legacy_ids.values()):
                self.assertEqual(row["is_active"], 0)

        self.assertEqual(
            list_position_history(self.db_path, legacy_ids[(legacy_phrases[0], "yandex")])[0]["snapshot_id"],
            history_ids[0],
        )
        self.assertEqual(
            list_position_history(self.db_path, legacy_ids[(legacy_phrases[1], "google")])[0]["snapshot_id"],
            history_ids[1],
        )
        with sqlite3.connect(self.db_path) as conn:
            common_ids = {
                row[0] for row in conn.execute(
                    "SELECT target_id FROM serp_project_common_queries"
                ).fetchall()
            }
        self.assertTrue(all(target_id not in common_ids for target_id in legacy_ids.values()))
        self.assertTrue(all(int(row["target_id"]) in common_ids for row in new_targets))

    def test_vibe_activation_migration_runs_once_and_preserves_later_manual_disable(self):
        vibe_targets = [
            row for row in list_query_targets(self.db_path)
            if row["business_slug"] == "vibe-coding"
        ]
        self.assertEqual(len(vibe_targets), 12)
        self.assertTrue(all(row["is_active"] == 1 for row in vibe_targets))

        set_query_target_active(self.db_path, vibe_targets[0]["target_id"], False)
        ensure_query_schema(self.db_path)
        refreshed = {
            row["target_id"]: row["is_active"]
            for row in list_query_targets(self.db_path)
        }
        self.assertEqual(refreshed[vibe_targets[0]["target_id"]], 0)
        self.assertTrue(all(
            refreshed[row["target_id"]] == 1 for row in vibe_targets[1:]
        ))

    def test_supports_same_keyword_in_different_countries_and_engines(self):
        business_id = self.business_id("vibe-coding")
        first = save_query_target(
            self.db_path, business_id=business_id, keyword="создание сайтов с ИИ",
            location_name="Россия", country_code="RU", search_engine="yandex",
        )
        second = save_query_target(
            self.db_path, business_id=business_id, keyword="создание сайтов с ИИ",
            location_name="Казахстан", country_code="KZ", search_engine="google",
        )
        self.assertNotEqual(first, second)
        self.assertEqual(len(list_query_targets(self.db_path, business_id=business_id)), 14)

    def test_rejects_duplicate_invalid_engine_and_invalid_country(self):
        business_id = self.business_id("vibe-coding")
        kwargs = dict(
            business_id=business_id, keyword="создание сайтов с ИИ",
            location_name="Россия", country_code="RU", search_engine="yandex",
        )
        save_query_target(self.db_path, **kwargs)
        with self.assertRaises(ValueError):
            save_query_target(self.db_path, **kwargs)
        with self.assertRaises(ValueError):
            save_query_target(
                self.db_path, business_id=business_id, keyword="x",
                location_name="Россия", country_code="RUS", search_engine="yandex",
            )
        with self.assertRaises(ValueError):
            save_query_target(
                self.db_path, business_id=business_id, keyword="x",
                location_name="Россия", country_code="RU", search_engine="bing",
            )

    def test_toggle_active_and_keep_position_history(self):
        target = list_query_targets(self.db_path)[0]
        snapshot_id = save_position_snapshot(
            self.db_path, target_id=target["target_id"], position=7,
            source="test-provider", result_url="https://example.ru/",
            metadata={"device": "desktop"},
        )
        set_query_target_active(self.db_path, target["target_id"], False)
        history = list_position_history(self.db_path, target["target_id"])
        self.assertEqual(history[0]["snapshot_id"], snapshot_id)
        self.assertEqual(history[0]["position"], 7)
        self.assertEqual(history[0]["metadata"], {"device": "desktop"})
        self.assertEqual(list_query_targets(self.db_path, include_inactive=False)[0]["target_id"] != target["target_id"], True)

    def test_snapshot_requires_valid_target_and_positive_position(self):
        with self.assertRaises(ValueError):
            save_position_snapshot(self.db_path, target_id=9999, position=1, source="provider")
        target = list_query_targets(self.db_path)[0]
        with self.assertRaises(ValueError):
            save_position_snapshot(self.db_path, target_id=target["target_id"], position=0, source="provider")


if __name__ == "__main__":
    unittest.main()
