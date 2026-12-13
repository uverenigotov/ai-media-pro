from datetime import datetime

import pytest

from serp_monitor.collector import CollectorNotConfigured, UnconfiguredCollector
from serp_monitor.config import DEFAULT_QUERIES, Settings
from serp_monitor.models import SearchObservation


def test_initial_query_set_contains_five_armavir_queries():
    assert len(DEFAULT_QUERIES) == 5
    assert all("Армавир" in query for query in DEFAULT_QUERIES)


def test_settings_readiness_does_not_require_secrets():
    assert Settings().readiness() == {
        "database_configured": False,
        "telegram_configured": False,
        "collector_configured": False,
    }


def test_observation_requires_timezone_aware_timestamp():
    observation = SearchObservation(
        query=DEFAULT_QUERIES[0],
        location="Армавир",
        source_kind="organic",
        observed_at=datetime(2026, 12, 13),
        provider="test",
        position=1,
    )
    with pytest.raises(ValueError, match="timezone-aware"):
        observation.validate()


def test_unconfigured_collector_does_not_fake_data():
    with pytest.raises(CollectorNotConfigured, match="No search requests were sent"):
        UnconfiguredCollector().collect(DEFAULT_QUERIES, "Армавир")
