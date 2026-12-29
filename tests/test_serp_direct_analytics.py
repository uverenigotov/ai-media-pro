from __future__ import annotations

import unittest
from unittest.mock import Mock

from serp_monitor import direct_analytics


class DirectAnalyticsRefreshTests(unittest.TestCase):
    def test_parse_goal_ids_normalizes_and_validates(self):
        self.assertEqual(
            direct_analytics.parse_goal_ids("580987584, 561255158;580987584"),
            ["580987584", "561255158"],
        )
        with self.assertRaisesRegex(ValueError, "только из цифр"):
            direct_analytics.parse_goal_ids("goal-id")
        with self.assertRaisesRegex(ValueError, "не более 10"):
            direct_analytics.parse_goal_ids([str(i) for i in range(11)])

    def test_refresh_search_query_report_saves_ready_snapshot(self):
        report = Mock(
            is_ready=True,
            rows=({"Query": "ремонт телевизоров армавир", "Clicks": "3"},),
            request_id="request-1",
        )
        client = Mock()
        client.get_search_query_statistics.return_value = report
        original_client = direct_analytics.YandexDirectReportsClient
        original_save = direct_analytics.save_report_snapshot
        try:
            direct_analytics.YandexDirectReportsClient = Mock(return_value=client)
            direct_analytics.save_report_snapshot = Mock(return_value="snapshot-1")
            result = direct_analytics.refresh_search_query_report(
                "registry.sqlite3",
                Mock(token="token"),
                campaign_ids=["713926442"],
                date_from="2026-12-23",
                date_to="2026-12-29",
                goal_ids="580987584,561255158",
            )
            self.assertEqual(result["status"], "saved")
            self.assertEqual(result["snapshot_id"], "snapshot-1")
            self.assertEqual(result["rows_count"], 1)
            self.assertEqual(result["campaign_ids"], ["713926442"])
            direct_analytics.save_report_snapshot.assert_called_once()
            self.assertEqual(
                client.get_search_query_statistics.call_args.kwargs["goal_ids"],
                ["580987584", "561255158"],
            )
        finally:
            direct_analytics.YandexDirectReportsClient = original_client
            direct_analytics.save_report_snapshot = original_save

    def test_refresh_search_query_report_returns_pending_parameters(self):
        report = Mock(
            is_ready=False, rows=(), request_id="queued-1",
            retry_in=20, reports_in_queue=2,
        )
        client = Mock()
        client.get_search_query_statistics.return_value = report
        original_client = direct_analytics.YandexDirectReportsClient
        original_save = direct_analytics.save_report_snapshot
        try:
            direct_analytics.YandexDirectReportsClient = Mock(return_value=client)
            direct_analytics.save_report_snapshot = Mock()
            result = direct_analytics.refresh_search_query_report(
                "registry.sqlite3",
                Mock(token="token"),
                campaign_ids=["713926442"],
                date_from="2026-12-23",
                date_to="2026-12-29",
                goal_ids=["580987584"],
                report_name="fixed-report-name",
            )
            self.assertEqual(result["status"], "pending")
            self.assertEqual(result["retry_in"], 20)
            self.assertEqual(result["pending_params"], {
                "date_from": "2026-12-23",
                "date_to": "2026-12-29",
                "campaign_ids": ["713926442"],
                "goal_ids": ["580987584"],
                "report_name": "fixed-report-name",
            })
            direct_analytics.save_report_snapshot.assert_not_called()
        finally:
            direct_analytics.YandexDirectReportsClient = original_client
            direct_analytics.save_report_snapshot = original_save

    def test_retry_requires_exact_pending_parameter_shape(self):
        with self.assertRaisesRegex(ValueError, "набор параметров"):
            direct_analytics.retry_search_query_report(
                "registry.sqlite3", Mock(token="token"), {"date_from": "2026-12-01"}
            )


if __name__ == "__main__":
    unittest.main()
