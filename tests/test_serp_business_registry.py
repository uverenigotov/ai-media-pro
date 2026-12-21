from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from serp_monitor.business_registry import (
    assign_campaign,
    ensure_business_schema,
    list_businesses,
    list_campaign_assignments,
    save_business,
    normalize_campaign_options,
)


class ZmeelovBusinessRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "data" / "serp_monitor.sqlite3"
        ensure_business_schema(self.db_path)

    def tearDown(self):
        self.temp.cleanup()

    def test_seeds_the_two_known_businesses_without_duplicates(self):
        first = list_businesses(self.db_path)
        ensure_business_schema(self.db_path)
        second = list_businesses(self.db_path)
        self.assertEqual(len(first), 2)
        self.assertEqual(len(second), 2)
        self.assertEqual(
            {item["slug"] for item in second},
            {"armavirtele-remont", "vibe-coding"},
        )

    def test_add_update_archive_and_keep_campaign_history(self):
        business_id = save_business(
            self.db_path,
            name="Новый проект",
            website="https://example.ru",
            category="Услуги",
            region="Россия",
        )
        assign_campaign(
            self.db_path,
            campaign_id="123456",
            business_id=business_id,
            campaign_name="Поиск — новый проект",
        )
        save_business(
            self.db_path,
            business_id=business_id,
            name="Обновлённый проект",
            website="https://example.ru",
            category="Услуги",
            region="Россия",
            is_active=False,
        )
        business = next(
            item for item in list_businesses(self.db_path)
            if item["business_id"] == business_id
        )
        self.assertEqual(business["name"], "Обновлённый проект")
        self.assertEqual(business["is_active"], 0)
        self.assertEqual(business["campaign_count"], 1)
        self.assertEqual({item["name"] for item in list_businesses(self.db_path, include_inactive=False)}, {"Армавиртелеремонт", "Vibe Coding"})
        self.assertEqual(list_campaign_assignments(self.db_path)[0]["business_name"], "Обновлённый проект")

    def test_campaign_id_must_be_numeric_and_business_must_exist(self):
        with self.assertRaises(ValueError):
            assign_campaign(self.db_path, campaign_id="abc", business_id=1)
        with self.assertRaises(ValueError):
            assign_campaign(self.db_path, campaign_id="123", business_id=9999)

    def test_normalize_campaign_options_filters_invalid_and_duplicates(self):
        options = normalize_campaign_options([
            {"Id": 123, "Name": "Search — Armavir"},
            {"Id": "123", "Name": "Duplicate"},
            {"Id": "456", "Name": ""},
            {"Id": "abc", "Name": "Invalid"},
            None,
        ])
        self.assertEqual(
            options,
            [
                {
                    "campaign_id": "123",
                    "campaign_name": "Search — Armavir",
                    "label": "123 — Search — Armavir",
                },
                {
                    "campaign_id": "456",
                    "campaign_name": "",
                    "label": "456 — Без названия",
                },
            ],
        )

    def test_website_must_be_http_or_https(self):
        with self.assertRaises(ValueError):
            save_business(self.db_path, name="Некорректный сайт", website="example.ru")


if __name__ == "__main__":
    unittest.main()
