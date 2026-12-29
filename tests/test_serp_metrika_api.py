from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from serp_monitor.metrika_api import (
    YandexMetrikaClient,
    YandexMetrikaConfig,
)


class _Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.body).encode("utf-8")


class YandexMetrikaClientTests(unittest.TestCase):
    @patch("serp_monitor.metrika_api.urlopen")
    def test_get_goals_uses_read_only_management_endpoint(self, mocked):
        mocked.return_value = _Response({"goals": [{"id": 123, "name": "lead"}]})
        client = YandexMetrikaClient(YandexMetrikaConfig("test-token"))
        goals = client.get_counter_goals("109234230")
        self.assertEqual(goals[0]["id"], 123)
        request = mocked.call_args.args[0]
        self.assertEqual(request.method, "GET")
        self.assertIn("/management/v1/counter/109234230/goals", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "OAuth test-token")

    @patch("serp_monitor.metrika_api.urlopen")
    def test_report_encodes_metrics_dimensions_and_dates(self, mocked):
        mocked.return_value = _Response({"data": [], "totals": [0, 0]})
        client = YandexMetrikaClient(YandexMetrikaConfig("test-token"))
        result = client.get_report(
            "109234230",
            date_from="2026-12-23",
            date_to="2026-12-29",
            metrics=["ym:s:visits", "ym:s:goal580987584reaches"],
            dimensions=["ym:s:trafficSource"],
        )
        self.assertEqual(result["data"], [])
        request = mocked.call_args.args[0]
        self.assertIn("ids=109234230", request.full_url)
        self.assertIn("ym%3As%3Avisits", request.full_url)
        self.assertIn("date1=2026-12-23", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "OAuth test-token")

    def test_goal_metrics_and_validation(self):
        self.assertEqual(
            YandexMetrikaClient.goal_metrics(["580987584", "561255158"]),
            ["ym:s:goal580987584reaches", "ym:s:goal561255158reaches"],
        )
        with self.assertRaisesRegex(ValueError, "только из цифр"):
            YandexMetrikaClient.goal_metrics(["bad-id"])
        with self.assertRaisesRegex(ValueError, "не может быть позже"):
            YandexMetrikaClient(YandexMetrikaConfig("test-token")).get_report(
                "109234230", date_from="2026-12-30", date_to="2026-12-29",
                metrics=["ym:s:visits"],
            )


if __name__ == "__main__":
    unittest.main()
