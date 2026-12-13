from datetime import datetime
import unittest

from serp_monitor.collector import CollectorNotConfigured, UnconfiguredCollector
from serp_monitor.config import DEFAULT_QUERIES, Settings
from serp_monitor.models import SearchObservation


class SerpMonitorTests(unittest.TestCase):
    def test_initial_query_set_contains_five_armavir_queries(self):
        self.assertEqual(len(DEFAULT_QUERIES), 5)
        self.assertTrue(all("Армавир" in query for query in DEFAULT_QUERIES))

    def test_settings_readiness_does_not_require_secrets(self):
        self.assertEqual(Settings().readiness(), {
            "database_configured": False,
            "telegram_configured": False,
            "collector_configured": False,
        })

    def test_observation_requires_timezone_aware_timestamp(self):
        observation = SearchObservation(
            query=DEFAULT_QUERIES[0],
            location="Армавир",
            source_kind="organic",
            observed_at=datetime(2026, 12, 13),
            provider="test",
            position=1,
        )
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            observation.validate()

    def test_unconfigured_collector_does_not_fake_data(self):
        with self.assertRaisesRegex(CollectorNotConfigured, "No search requests were sent"):
            UnconfiguredCollector().collect(DEFAULT_QUERIES, "Армавир")


if __name__ == "__main__":
    unittest.main()
