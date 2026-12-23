from __future__ import annotations

import unittest
from unittest.mock import patch

from serp_monitor.neon_history import mirror_snapshot


class _RecordingConnection:
    def __init__(self):
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, statement, params=()):
        self.statements.append((statement, params))


class NeonHistoryIdnTests(unittest.TestCase):
    def test_persisted_snapshot_recognizes_cyrillic_owned_site(self):
        connection = _RecordingConnection()
        owned_url = "https://ремонт-тв.рф/"
        result_url = "https://www.ремонт-тв.рф/uslugi"
        expected_domain = "ремонт-тв.рф".encode("idna").decode("ascii")

        with patch("publishing.store.get_database_provider",
                   return_value="neon_postgresql"), \
             patch("serp_monitor.neon_history.ensure_neon_serp_schema",
                   return_value=True), \
             patch("serp_monitor.neon_history._connection",
                   return_value=connection):
            result = mirror_snapshot(
                "unused-db-path",
                snapshot_id="idn-owned-site-snapshot",
                target={
                    "business_slug": "test-business",
                    "keyword": "ремонт телевизоров",
                    "location_name": "Армавир",
                    "country_code": "RU",
                    "search_engine": "yandex",
                },
                snapshot={
                    "checked_at": "2026-12-23T12:00:00Z",
                    "organic": [{
                        "position": 4,
                        "url": result_url,
                        "title": "Собственный сайт",
                    }],
                    "ads": [],
                },
                provider="xmlstock_yandex_live",
                status="success",
                owned_sites=[{
                    "url": owned_url,
                    "domain": "ремонт-тв.рф",
                    "label": "Собственный сайт",
                }],
            )

        self.assertEqual(result["status"], "saved")
        result_inserts = [
            params for statement, params in connection.statements
            if "INSERT INTO zmeelov_serp_snapshot_results" in statement
        ]
        self.assertEqual(len(result_inserts), 1)
        self.assertEqual(result_inserts[0][3], expected_domain)
        self.assertTrue(result_inserts[0][10])
        self.assertEqual(result_inserts[0][11], owned_url)

        owned_position_inserts = [
            params for statement, params in connection.statements
            if "INSERT INTO zmeelov_serp_owned_site_positions" in statement
        ]
        self.assertEqual(len(owned_position_inserts), 1)
        self.assertEqual(owned_position_inserts[0][5], 4)
        self.assertEqual(owned_position_inserts[0][6], result_url)


if __name__ == "__main__":
    unittest.main()
