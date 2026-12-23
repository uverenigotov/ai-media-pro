from __future__ import annotations

import unittest
from unittest.mock import patch

from serp_monitor.scheduler_alerts import (
    compare_snapshot_rows,
    periodic_report_lines,
    record_scheduler_notification,
)


class SerpSchedulerAlertTests(unittest.TestCase):
    def test_owned_site_entry_exit_and_position_changes(self):
        events = compare_snapshot_rows(
            old_owned=[
                {"site_url": "https://move.example", "position": 8},
                {"site_url": "https://leave.example", "position": 5},
            ],
            new_owned=[
                {"site_url": "https://new.example", "position": 7},
                {"site_url": "https://move.example", "position": 3},
            ],
            old_competitors=[],
            new_competitors=[],
        )
        by_entity = {event["entity"]: event["event_type"] for event in events}
        self.assertEqual(by_entity["https://new.example"], "site_entered_top10")
        self.assertEqual(by_entity["https://leave.example"], "site_left_top10")
        self.assertEqual(by_entity["https://move.example"], "site_position_up")

    def test_competitor_changes_respect_default_three_position_threshold(self):
        events = compare_snapshot_rows(
            old_owned=[],
            new_owned=[],
            old_competitors=[
                {"domain": "stable.example", "position": 4},
                {"domain": "shift.example", "position": 2},
                {"domain": "leave.example", "position": 9},
            ],
            new_competitors=[
                {"domain": "stable.example", "position": 5},
                {"domain": "shift.example", "position": 6},
                {"domain": "enter.example", "position": 8},
            ],
        )
        by_entity = {event["entity"]: event["event_type"] for event in events}
        self.assertEqual(by_entity["shift.example"], "competitor_position_changed")
        self.assertEqual(by_entity["enter.example"], "competitor_entered_top10")
        self.assertEqual(by_entity["leave.example"], "competitor_left_top10")
        self.assertNotIn("stable.example", by_entity)

    def test_competitor_shift_threshold_can_be_lowered(self):
        events = compare_snapshot_rows(
            old_owned=[],
            new_owned=[],
            old_competitors=[{"domain": "small-move.example", "position": 4}],
            new_competitors=[{"domain": "small-move.example", "position": 5}],
            competitor_shift_threshold=1,
        )
        self.assertEqual(events[0]["event_type"], "competitor_position_changed")

    def test_notification_storage_failure_is_best_effort(self):
        with patch("publishing.store.connect", side_effect=RuntimeError("database unavailable")):
            event_id = record_scheduler_notification(
                "unused.sqlite",
                run_id="run-1",
                event_type="test",
                severity="info",
                message="test notification",
            )
        self.assertEqual(event_id, "")

    def test_periodic_report_lines_include_period_and_budget(self):
        lines = periodic_report_lines({
            "report_type": "daily",
            "period_start": "2026-12-24",
            "period_end": "2026-12-24",
            "runs_count": 2,
            "requests_total": 20,
            "xmlstock_requests": 10,
            "estimated_xmlstock_cost_rub": 0.25,
            "changes_count": 3,
        })
        joined = " ".join(lines)
        self.assertIn("Ежедневный отчёт", joined)
        self.assertIn("0.250 ₽", joined)
        self.assertIn("изменений: 3", joined)


if __name__ == "__main__":
    unittest.main()
