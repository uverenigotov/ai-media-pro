from __future__ import annotations

import unittest

from serp_monitor.ai_dispatcher import AnalysisContext, analyze_dataset
from serp_monitor.analytics_adapter import _build_saved_serp_event_sources


class ZmeelovAIAnalystTests(unittest.TestCase):
    def test_analyst_builds_hypotheses_and_prioritized_action_plan(self):
        result = analyze_dataset(
            context=AnalysisContext(project_name="ArmavirteleRemont"),
            serp_event_rows=[{
                "event_type": "owned_site_left_top10",
                "subject": "armavirteleremont.ru",
                "old_position": 5,
                "new_position": 11,
                "is_factual": True,
                "older_snapshot_id": "old",
                "newer_snapshot_id": "new",
            }],
            owned_page_rows=[{
                "business_name": "Армавиртелеремонт",
                "url": "https://armavirteleremont.ru/",
                "page_health": {
                    "level": "weak",
                    "score": 45,
                    "issues": ["Не найден H1.", "Мало текстового содержания."],
                },
            }],
            competitor_page_rows=[{
                "status": "ok",
                "competitor_domain": "competitor.example",
                "page_url": "https://competitor.example/service",
                "report": {"analysis": {"score": 85, "matched_terms": ["ремонт", "телевизоров"]}},
            }],
            query_suggestion_rows=[{
                "status": "new",
                "keyword": "ремонт матриц телевизоров",
                "evidence_score": 65,
                "distinct_domains": 3,
            }],
            collection_issue_rows=[{"event_type": "incomplete_collection", "is_factual": False}],
        )
        codes = {item["code"] for item in result.findings}
        self.assertTrue({
            "owned_site_left_top10", "owned_page_weak", "competitor_page_strength",
            "new_query_opportunities", "serp_collection_quality",
        }.issubset(codes))
        self.assertEqual(result.explanations[0]["confidence"], "гипотеза, не доказанная причина")
        self.assertEqual(result.action_plan[0]["priority"], "P1")
        self.assertTrue(all(item["requires_user_approval"] for item in result.action_plan))
        self.assertFalse(result.dispatcher["external_api_called"])
        self.assertFalse(result.dispatcher["paid_route_used"])

    def test_saved_snapshot_classifier_separates_ranking_facts_and_collection_issues(self):
        sources = {
            "snapshot_headers": [
                {"snapshot_id": "old", "target_id": 10, "business_id": 1,
                 "captured_at": "2026-12-24T10:00:00Z", "provider": "xmlstock",
                 "status": "success", "reliability": "provider_measured", "organic_count": 3},
                {"snapshot_id": "new", "target_id": 10, "business_id": 1,
                 "captured_at": "2026-12-25T10:00:00Z", "provider": "xmlstock",
                 "status": "success", "reliability": "provider_measured", "organic_count": 3},
            ],
            "snapshot_results": [
                {"snapshot_id": "old", "result_type": "organic", "domain": "demo.ru",
                 "position": 5, "result_url": "https://demo.ru/"},
                {"snapshot_id": "old", "result_type": "organic", "domain": "alpha.example",
                 "position": 2, "result_url": "https://alpha.example/"},
                {"snapshot_id": "old", "result_type": "organic", "domain": "beta.example",
                 "position": 7, "result_url": "https://beta.example/"},
                {"snapshot_id": "new", "result_type": "organic", "domain": "demo.ru",
                 "position": 11, "result_url": "https://demo.ru/"},
                {"snapshot_id": "new", "result_type": "organic", "domain": "alpha.example",
                 "position": 4, "result_url": "https://alpha.example/"},
                {"snapshot_id": "new", "result_type": "organic", "domain": "gamma.example",
                 "position": 8, "result_url": "https://gamma.example/"},
            ],
            "owned_sites": [{"site_id": 5, "business_id": 1, "url": "https://demo.ru", "domain": "demo.ru"}],
            "run_journal": [
                {"target_id": 10, "status": "partial", "provider": "xmlstock",
                 "metadata_json": '{"warnings":["truncated"]}'},
                {"target_id": 10, "status": "error", "provider": "xmlstock",
                 "error_type": "TimeoutError", "error_message": "timeout"},
            ],
        }
        options = {
            "businesses": [{"business_id": 1, "slug": "demo"}],
            "targets": [{"target_id": 10, "business_id": 1, "keyword": "ремонт телевизоров",
                         "location_name": "Armavir", "search_engine": "yandex"}],
        }
        _build_saved_serp_event_sources(sources, options)
        facts = {row["event_type"] for row in sources["serp_event_rows"]}
        issues = {row["event_type"] for row in sources["collection_issue_rows"]}
        self.assertIn("owned_site_left_top10", facts)
        self.assertIn("competitor_disappeared", facts)
        self.assertEqual(issues, {"incomplete_collection", "collection_error"})

    def test_collection_errors_are_classified_even_without_snapshots(self):
        sources = {
            "snapshot_headers": [],
            "snapshot_results": [],
            "owned_sites": [],
            "run_journal": [{
                "target_id": 10, "status": "error", "provider": "xmlstock",
                "error_type": "TimeoutError", "error_message": "timeout",
            }],
        }
        options = {
            "businesses": [{"business_id": 1, "slug": "demo"}],
            "targets": [{"target_id": 10, "business_id": 1, "keyword": "ремонт",
                         "location_name": "Armavir", "search_engine": "yandex"}],
        }
        _build_saved_serp_event_sources(sources, options)
        self.assertEqual(sources["serp_event_rows"], [])
        self.assertEqual(len(sources["collection_issue_rows"]), 1)
        self.assertEqual(sources["collection_issue_rows"][0]["event_type"], "collection_error")


if __name__ == "__main__":
    unittest.main()
