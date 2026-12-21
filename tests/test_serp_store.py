from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from serp_monitor.store import (
    ensure_report_schema,
    get_report_snapshot_rows,
    list_report_snapshots,
    save_report_snapshot,
)


class ZmeelovReportStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "zmeelov.sqlite3"
        self.provider_patch = patch("publishing.store.get_database_url", return_value="")
        self.provider_patch.start()
        self.addCleanup(self.provider_patch.stop)
        ensure_report_schema(self.db_path)

    def tearDown(self):
        self.temp.cleanup()

    def test_save_and_read_report_snapshot(self):
        snapshot_id = save_report_snapshot(
            self.db_path,
            date_from="2026-12-01",
            date_to="2026-12-20",
            report_name="Zmeelov test",
            campaign_ids=["123"],
            request_id="request-1",
            rows=[{
                "Date": "2026-12-20",
                "CampaignId": "123",
                "CampaignName": "Test campaign",
                "Impressions": "1000",
                "Clicks": "25",
                "Cost": "120.50",
                "Ctr": "2.5",
                "AvgCpc": "4.82",
            }],
        )
        snapshots = list_report_snapshots(self.db_path)
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0]["snapshot_id"], snapshot_id)
        self.assertEqual(snapshots[0]["campaign_ids"], ["123"])
        self.assertEqual(snapshots[0]["rows_count"], 1)

        rows = get_report_snapshot_rows(self.db_path, snapshot_id)
        self.assertEqual(rows[0]["campaign_id"], "123")
        self.assertEqual(rows[0]["impressions"], 1000)
        self.assertEqual(rows[0]["cost"], 120.5)
        self.assertEqual(rows[0]["raw_data"]["CampaignName"], "Test campaign")

    def test_empty_snapshot_and_schema_initialization_are_idempotent(self):
        ensure_report_schema(self.db_path)
        snapshot_id = save_report_snapshot(
            self.db_path,
            date_from="2026-12-01",
            date_to="2026-12-01",
            report_name="Empty report",
            rows=[],
        )
        self.assertEqual(list_report_snapshots(self.db_path)[0]["snapshot_id"], snapshot_id)
        self.assertEqual(get_report_snapshot_rows(self.db_path, snapshot_id), [])

    def test_snapshot_limit_is_bounded(self):
        for index in range(3):
            save_report_snapshot(
                self.db_path,
                date_from="2026-12-01",
                date_to="2026-12-01",
                report_name=f"Report {index}",
                rows=[],
            )
        self.assertEqual(len(list_report_snapshots(self.db_path, limit=2)), 2)


if __name__ == "__main__":
    unittest.main()
