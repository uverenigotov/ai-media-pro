from __future__ import annotations

from unittest.mock import Mock

import pytest

from serp_monitor import direct_analytics


def test_parse_goal_ids_normalizes_and_validates():
    assert direct_analytics.parse_goal_ids("580987584, 561255158;580987584") == [
        "580987584", "561255158"
    ]
    with pytest.raises(ValueError, match="только из цифр"):
        direct_analytics.parse_goal_ids("goal-id")
    with pytest.raises(ValueError, match="не более 10"):
        direct_analytics.parse_goal_ids([str(i) for i in range(11)])


def test_refresh_search_query_report_saves_ready_snapshot(monkeypatch):
    report = Mock(
        is_ready=True,
        rows=({"Query": "ремонт телевизоров армавир", "Clicks": "3"},),
        request_id="request-1",
    )
    client = Mock()
    client.get_search_query_statistics.return_value = report
    monkeypatch.setattr(direct_analytics, "YandexDirectReportsClient", Mock(return_value=client))
    save = Mock(return_value="snapshot-1")
    monkeypatch.setattr(direct_analytics, "save_report_snapshot", save)

    result = direct_analytics.refresh_search_query_report(
        "registry.sqlite3",
        Mock(token="token"),
        campaign_ids=["713926442"],
        date_from="2026-12-23",
        date_to="2026-12-29",
        goal_ids="580987584,561255158",
    )

    assert result["status"] == "saved"
    assert result["snapshot_id"] == "snapshot-1"
    assert result["rows_count"] == 1
    assert result["campaign_ids"] == ["713926442"]
    save.assert_called_once()
    assert save.call_args.kwargs["request_id"] == "request-1"
    assert client.get_search_query_statistics.call_args.kwargs["goal_ids"] == [
        "580987584", "561255158"
    ]


def test_refresh_search_query_report_returns_exact_pending_parameters(monkeypatch):
    report = Mock(
        is_ready=False, rows=(), request_id="queued-1",
        retry_in=20, reports_in_queue=2,
    )
    client = Mock()
    client.get_search_query_statistics.return_value = report
    monkeypatch.setattr(direct_analytics, "YandexDirectReportsClient", Mock(return_value=client))
    save = Mock()
    monkeypatch.setattr(direct_analytics, "save_report_snapshot", save)

    result = direct_analytics.refresh_search_query_report(
        "registry.sqlite3",
        Mock(token="token"),
        campaign_ids=["713926442"],
        date_from="2026-12-23",
        date_to="2026-12-29",
        goal_ids=["580987584"],
        report_name="fixed-report-name",
    )

    assert result["status"] == "pending"
    assert result["retry_in"] == 20
    assert result["pending_params"] == {
        "date_from": "2026-12-23",
        "date_to": "2026-12-29",
        "campaign_ids": ["713926442"],
        "goal_ids": ["580987584"],
        "report_name": "fixed-report-name",
    }
    save.assert_not_called()


def test_retry_requires_exact_pending_parameter_shape():
    with pytest.raises(ValueError, match="набор параметров"):
        direct_analytics.retry_search_query_report(
            "registry.sqlite3", Mock(token="token"), {"date_from": "2026-12-01"}
        )
