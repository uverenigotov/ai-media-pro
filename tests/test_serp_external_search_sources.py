from __future__ import annotations

import unittest

from serp_monitor.ai_dispatcher import AnalysisContext, AnalysisResult
from serp_monitor.external_search_sources import (
    _webmaster_query_rows,
    attach_external_source_insights,
)


class ExternalSearchSourcesTests(unittest.TestCase):
    def test_safe_number_handles_yandex_numeric_strings(self):
        from serp_monitor.external_search_sources import _safe_number

        self.assertEqual(_safe_number("12,5"), 12.5)
        self.assertEqual(_safe_number("—"), 0.0)
        self.assertEqual(_safe_number(None), 0.0)

    def test_webmaster_query_rows_aggregate_daily_values_and_average_position(self):
        payload = {
            "text_indicator_to_statistics": [{
                "text_indicator": {"type": "QUERY", "value": "ремонт телевизоров армавир"},
                "popular_complementary_indicator": {"type": "URL", "value": "https://example.ru/remont"},
                "statistics": [
                    {"date": "2026-12-28", "field": "IMPRESSIONS", "value": 20},
                    {"date": "2026-12-29", "field": "IMPRESSIONS", "value": 10},
                    {"date": "2026-12-28", "field": "CLICKS", "value": 2},
                    {"date": "2026-12-29", "field": "CLICKS", "value": 1},
                    {"date": "2026-12-28", "field": "POSITION", "value": 4},
                    {"date": "2026-12-29", "field": "POSITION", "value": 6},
                ],
            }]
        }
        rows = _webmaster_query_rows(payload)
        self.assertEqual(rows[0]["Показы"], 30)
        self.assertEqual(rows[0]["Клики"], 3)
        self.assertEqual(rows[0]["Средняя позиция"], 5.0)
        self.assertEqual(rows[0]["Связанный URL / запрос"], "https://example.ru/remont")

    def test_external_snapshots_persist_and_load_per_project(self):
        import tempfile
        from pathlib import Path

        from serp_monitor.analytics_adapter import _load_external_analytics_snapshots
        from serp_monitor.external_analytics_store import save_external_analytics_snapshot

        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "external.sqlite3"
            save_external_analytics_snapshot(
                db_path,
                source="metrika",
                business_id=1,
                site_id=5,
                date_from="2026-12-23",
                date_to="2026-12-29",
                payload={"counter_id": "109234230", "report": {"totals": [100]}},
            )
            save_external_analytics_snapshot(
                db_path,
                source="webmaster",
                business_id=1,
                site_id=5,
                date_from="",
                date_to="",
                payload={"host_id": "https:example.ru:443", "summary": {"sqi": 12}},
            )
            loaded = _load_external_analytics_snapshots(
                db_path, business_id=1, site_id=5
            )
            self.assertEqual(loaded["metrika"]["counter_id"], "109234230")
            self.assertEqual(loaded["metrika"]["report"]["totals"], [100])
            self.assertEqual(loaded["webmaster"]["summary"]["sqi"], 12)
            self.assertNotIn(
                "metrika",
                _load_external_analytics_snapshots(db_path, business_id=2, site_id=5),
            )

    def test_external_snapshots_are_attached_only_to_matching_business(self):
        result = AnalysisResult(
            context=AnalysisContext(project_name="Армавиртелеремонт"),
            summary="test",
        )
        state = {
            "zmeelov_metrika_snapshot": {
                "business_id": 1,
                "counter_id": "109234230",
                "date_from": "2026-12-23",
                "date_to": "2026-12-29",
                "goals": [{"id": 580987584, "name": "Отправка формы"}],
                "metrics": ["ym:s:visits", "ym:s:goal580987584reaches"],
                "report": {
                    "totals": [100, 4],
                    "data": [],
                },
            },
            "zmeelov_webmaster_snapshot": {
                "business_id": 1,
                "site_url": "https://example.ru",
                "host_id": "https:example.ru:443",
                "summary": {
                    "sqi": 10, "searchable_pages_count": 20,
                    "excluded_pages_count": 3, "site_problems": {"FATAL": 1},
                },
                "queries": {
                    "text_indicator_to_statistics": [{
                        "text_indicator": {"type": "QUERY", "value": "ремонт телевизоров"},
                        "popular_complementary_indicator": {"type": "URL", "value": "https://example.ru/remont"},
                        "statistics": [
                            {"date": "2026-12-29", "field": "IMPRESSIONS", "value": 15},
                            {"date": "2026-12-29", "field": "CLICKS", "value": 0},
                            {"date": "2026-12-29", "field": "POSITION", "value": 12},
                        ],
                    }]
                },
            },
        }
        counts = attach_external_source_insights(result, state, 1)
        self.assertEqual(counts, {"metrika": 0, "webmaster_queries": 1})
        self.assertEqual(result.metrics["metrika_visits"], 100)
        self.assertEqual(result.metrics["webmaster_indexed_pages"], 20)
        self.assertTrue(any(item["code"] == "webmaster_indexing_critical" for item in result.findings))
        self.assertTrue(any(item["code"] == "webmaster_organic_query" for item in result.findings))
        self.assertEqual(len(result.action_plan), 1)

        other = AnalysisResult(
            context=AnalysisContext(project_name="Другой проект"),
            summary="test",
        )
        ignored = attach_external_source_insights(other, state, 2)
        self.assertEqual(ignored, {"metrika": 0, "webmaster_queries": 0})
        self.assertEqual(other.findings, [])


if __name__ == "__main__":
    unittest.main()
