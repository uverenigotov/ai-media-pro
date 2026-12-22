from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from serp_monitor.direct_api import YandexDirectConfig
from serp_monitor.reports_api import (
    YandexDirectReportError,
    YandexDirectReportsClient,
    parse_report_tsv,
)


class _FakeResponse:
    def __init__(self, body, status=200, headers=None):
        self._body = body
        self.status = status
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self._body.encode("utf-8") if isinstance(self._body, str) else self._body


class YandexDirectReportsTests(unittest.TestCase):
    def setUp(self):
        self.client = YandexDirectReportsClient(
            YandexDirectConfig(token="private-token", client_login=None)
        )

    @patch("serp_monitor.reports_api.urlopen")
    def test_campaign_statistics_request_and_tsv_parse(self, mocked):
        mocked.return_value = _FakeResponse(
            "Date\tCampaignId\tCampaignName\tImpressions\tClicks\tCost\tCtr\tAvgCpc\n"
            "2026-12-20\t123\tTest campaign\t1000\t25\t120.50\t2.5\t4.82\n",
            headers={"RequestId": "report-1"},
        )
        report = self.client.get_campaign_statistics(
            date_from="2026-12-20",
            date_to="2026-12-20",
            campaign_ids=["123"],
        )
        self.assertTrue(report.is_ready)
        self.assertEqual(report.rows[0]["CampaignId"], "123")
        self.assertEqual(report.rows[0]["Cost"], "120.50")
        self.assertEqual(report.request_id, "report-1")

        request = mocked.call_args.args[0]
        self.assertEqual(request.method, "POST")
        self.assertIn("/json/v501/reports", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "Bearer private-token")
        self.assertEqual(request.get_header("Returnmoneyinmicros"), "false")
        payload = json.loads(request.data.decode("utf-8"))["params"]
        self.assertEqual(payload["ReportType"], "CUSTOM_REPORT")
        self.assertEqual(payload["SelectionCriteria"]["Filter"][0]["Values"], ["123"])
        self.assertIn("Cost", payload["FieldNames"])

    @patch("serp_monitor.reports_api.urlopen")
    def test_search_query_report_includes_queries_and_conversion_metrics(self, mocked):
        mocked.return_value = _FakeResponse(
            "Date\tCampaignId\tCampaignName\tAdGroupId\tAdGroupName\tQuery\tClicks\tConversions_1001_LC\n"
            "2026-12-20\t123\tTest campaign\t456\tGroup A\tремонт телевизоров\t12\t2\n",
            headers={"RequestId": "query-report-1"},
        )
        report = self.client.get_search_query_statistics(
            date_from="2026-12-20",
            date_to="2026-12-20",
            campaign_ids=["123"],
            goal_ids=["1001", "1002"],
        )
        self.assertTrue(report.is_ready)
        self.assertEqual(report.rows[0]["Query"], "ремонт телевизоров")
        self.assertEqual(report.rows[0]["Conversions_1001_LC"], "2")
        self.assertEqual(report.request_id, "query-report-1")

        request = mocked.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))["params"]
        self.assertEqual(payload["ReportType"], "SEARCH_QUERY_PERFORMANCE_REPORT")
        self.assertEqual(payload["Goals"], ["1001", "1002"])
        self.assertIn("_G_", payload["ReportName"])
        self.assertEqual(payload["SelectionCriteria"]["Filter"][0]["Values"], ["123"])
        self.assertIn("Query", payload["FieldNames"])
        self.assertIn("Conversions_1001_LC", payload["FieldNames"])
        self.assertNotIn("Conversions", payload["FieldNames"])
        self.assertIn("CostPerConversion_1001_LC", payload["FieldNames"])
        self.assertIn("Revenue_1002_LC", payload["FieldNames"])

    def test_search_query_report_validates_goal_ids_and_limit(self):
        with self.assertRaisesRegex(ValueError, "ID целей"):
            self.client.get_search_query_statistics(
                date_from="2026-12-01", date_to="2026-12-20", goal_ids=["goal-x"]
            )
        with self.assertRaisesRegex(ValueError, "не более 10"):
            self.client.get_search_query_statistics(
                date_from="2026-12-01",
                date_to="2026-12-20",
                goal_ids=[str(i) for i in range(11)],
            )

    @patch("serp_monitor.reports_api.urlopen")
    def test_offline_report_returns_retry_metadata_without_polling(self, mocked):
        mocked.return_value = _FakeResponse(
            "", status=201, headers={"retryIn": "15", "reportsInQueue": "2"}
        )
        report = self.client.get_campaign_statistics(
            date_from="2026-12-01", date_to="2026-12-20"
        )
        self.assertEqual(report.status, 201)
        self.assertFalse(report.is_ready)
        self.assertEqual(report.retry_in, 15)
        self.assertEqual(report.reports_in_queue, 2)
        self.assertEqual(mocked.call_count, 1)

    @patch("serp_monitor.reports_api.urlopen")
    def test_api_error_does_not_expose_oauth_token(self, mocked):
        from urllib.error import HTTPError
        from io import BytesIO

        error = HTTPError(
            "https://api.direct.yandex.com/json/v501/reports",
            400,
            "Bad Request",
            {"RequestId": "bad-1"},
            BytesIO(b'{"error":{"error_code":123,"error_detail":"Invalid report"}}'),
        )
        mocked.side_effect = error
        with self.assertRaises(YandexDirectReportError) as caught:
            self.client.get_campaign_statistics(
                date_from="2026-12-01", date_to="2026-12-20"
            )
        self.assertIn("Invalid report", str(caught.exception))
        self.assertNotIn("private-token", str(caught.exception))
        self.assertEqual(caught.exception.api_code, 123)

    def test_invalid_dates_and_campaign_ids_are_rejected(self):
        with self.assertRaises(ValueError):
            self.client.get_campaign_statistics(date_from="yesterday", date_to="2026-12-20")
        with self.assertRaises(ValueError):
            self.client.get_campaign_statistics(date_from="20261201", date_to="2026-12-20")
        with self.assertRaises(ValueError):
            self.client.get_campaign_statistics(date_from="2026-12-21", date_to="2026-12-20")
        with self.assertRaises(ValueError):
            self.client.get_campaign_statistics(
                date_from="2026-12-01", date_to="2026-12-20", campaign_ids=["abc"]
            )

    def test_tsv_parser_ignores_blank_and_mismatched_rows(self):
        columns, rows = parse_report_tsv("A\tB\n1\t2\n\nsummary\n")
        self.assertEqual(columns, ("A", "B"))
        self.assertEqual(rows, ({"A": "1", "B": "2"},))


if __name__ == "__main__":
    unittest.main()
