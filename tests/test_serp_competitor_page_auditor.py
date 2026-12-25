from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from serp_monitor.competitor_page_auditor import (
    analyze_competitor_page,
    audit_competitor_pages,
    list_competitor_page_audit_pages,
    list_competitor_page_audit_runs,
)


class ZmeelovCompetitorPageAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "data" / "serp_monitor.sqlite3"
        self.target = {
            "target_id": 41, "business_id": 1,
            "keyword": "ремонт подсветки телевизора в Армавире",
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_analysis_scores_page_and_explains_missing_signals(self):
        page = {
            "status": "ok",
            "title": "Ремонт подсветки телевизора в Армавире",
            "description": "Диагностика и ремонт подсветки телевизоров",
            "canonical": "https://rival.example/service/",
            "meta_robots": "index,follow",
            "h1": ["Ремонт подсветки телевизора"],
            "h2": ["Диагностика"],
            "text": "Ремонт подсветки телевизора в Армавире " * 30,
            "word_count": 180,
            "truncated": False,
        }
        result = analyze_competitor_page(page, keyword=self.target["keyword"], position=3)
        self.assertEqual(result["score"], 100)
        self.assertEqual(result["assessment"], "stronger_on_page_signals")
        self.assertIn("армавире", result["matched_terms"])
        self.assertEqual(result["recommendations"], [
            "Критичных базовых пробелов по проверенным полям не обнаружено."
        ])

    def test_fetch_error_is_not_misclassified_as_weak_seo(self):
        result = analyze_competitor_page(
            {"status": "robots_blocked", "title": "", "word_count": 0},
            keyword=self.target["keyword"],
        )
        self.assertIsNone(result["score"])
        self.assertEqual(result["assessment"], "not_assessed")
        self.assertIn("ошибка/ограничение доступа", result["recommendations"][0])

    def test_audit_persists_bounded_page_reports(self):
        observations = [
            {"result_type": "organic", "page_url": "https://rival.example/a/",
             "canonical_domain": "rival.example", "position": 2, "result_title": "Ремонт TV",
             "snippet": "Описание"},
            {"result_type": "ad", "page_url": "https://ads.example/",
             "canonical_domain": "ads.example", "position": 1},
            {"result_type": "organic", "page_url": "https://rival.example/a/",
             "canonical_domain": "rival.example", "position": 4},
            {"result_type": "organic", "page_url": "https://rival.example/b/",
             "canonical_domain": "rival.example", "position": 5, "result_title": "Страница B"},
        ]

        def fake_fetch(url):
            return {
                "status": "ok", "http_status": 200, "url": url,
                "title": "Ремонт подсветки телевизора",
                "description": "Ремонт телевизоров в Армавире",
                "canonical": url, "meta_robots": "index,follow",
                "h1": ["Ремонт подсветки"], "h2": [], "h3": [],
                "text": "ремонт подсветки телевизора Армавир " * 40,
                "word_count": 160, "truncated": False,
            }

        with patch(
            "serp_monitor.competitor_page_auditor._candidate_observations",
            return_value=observations[:1] + observations[3:],
        ):
            report = audit_competitor_pages(
                self.db_path, self.target, observations=observations, fetcher=fake_fetch, limit=2
            )
        self.assertEqual(report["status"], "success")
        self.assertEqual(len(report["reports"]), 2)
        self.assertEqual(len(list_competitor_page_audit_runs(self.db_path, target_id=41)), 1)
        saved = list_competitor_page_audit_pages(self.db_path, run_id=report["run_id"])
        self.assertEqual(len(saved), 2)
        self.assertEqual(saved[0]["status"], "ok")

    def test_fetch_failure_keeps_partial_status_and_no_fake_score(self):
        observations = [{
            "result_type": "organic", "page_url": "https://rival.example/",
            "canonical_domain": "rival.example", "position": 7,
        }]
        with patch(
            "serp_monitor.competitor_page_auditor._candidate_observations",
            return_value=observations,
        ):
            report = audit_competitor_pages(
                self.db_path, self.target, observations=observations,
                fetcher=lambda _url: (_ for _ in ()).throw(TimeoutError("timeout")),
            )
        self.assertEqual(report["status"], "partial")
        self.assertIsNone(report["reports"][0]["analysis"]["score"])
        self.assertEqual(report["reports"][0]["analysis"]["assessment"], "not_assessed")


if __name__ == "__main__":
    unittest.main()
