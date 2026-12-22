from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from serp_monitor.store import (
    _number,
    get_report_snapshot_rows,
    list_report_snapshots,
    save_report_snapshot,
    test_report_storage,
    StorageDiagnosticError,
    _safe_storage_error,
)


class _FakePsycopgCursor:
    def __init__(self):
        self.batch_calls = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def executemany(self, statement, parameters):
        self.batch_calls.append((statement, list(parameters)))


class _LegacyRawPsycopgConnection:
    """Reproduce the raw psycopg Connection shape: no executemany method."""

    def __init__(self):
        self.statements = []
        self.cursor_instance = _FakePsycopgCursor()

    def execute(self, statement, parameters=()):
        self.statements.append((statement, parameters))
        return None

    def cursor(self):
        return self.cursor_instance

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


class ZmeelovReportStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "zmeelov_reports.sqlite3"
        # Keep these tests deterministic and isolated from any developer DATABASE_URL.
        self.database_url_patch = patch("publishing.store.get_database_url", return_value="")
        self.database_url_patch.start()

    def tearDown(self):
        self.database_url_patch.stop()
        self.temp.cleanup()

    def test_snapshot_write_wraps_legacy_raw_psycopg_connection(self):
        raw = _LegacyRawPsycopgConnection()
        self.assertFalse(hasattr(raw, "executemany"))

        with patch("serp_monitor.store.connect", return_value=raw):
            snapshot_id = save_report_snapshot(
                self.db_path,
                date_from="2026-12-14",
                date_to="2026-12-14",
                rows=[{
                    "Date": "2026-12-14",
                    "CampaignId": "711025225",
                    "CampaignName": "Армавиртелеремонт",
                    "Impressions": 12,
                    "Clicks": 3,
                    "Cost": "4.50",
                }],
                report_name="legacy-raw-connection-regression",
            )

        self.assertTrue(snapshot_id)
        insert_calls = [
            (statement, parameters)
            for statement, parameters in raw.statements
            if "INSERT INTO serp_report_rows" in statement
        ]
        self.assertEqual(len(insert_calls), 1)
        statement, parameters = insert_calls[0]
        self.assertIn("VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", statement)
        self.assertEqual(parameters[0], snapshot_id)
        self.assertEqual(parameters[1:4], ("2026-12-14", "711025225", "Армавиртелеремонт"))
        self.assertEqual(parameters[4:6], (12, 3))

    def test_save_snapshot_persists_metadata_rows_and_raw_report_data(self):
        source_rows = [
            {
                "Date": "2026-12-14",
                "CampaignId": 711025225,
                "CampaignName": "Армавиртелеремонт",
                "Impressions": "1 021",
                "Clicks": "74",
                "Cost": "135,590000",
                "Ctr": "7,247796",
                "AvgCpc": "1,832297",
                "ExtraField": "исходное значение",
            },
            {
                "Date": "2026-12-15",
                "CampaignId": 711025225,
                "CampaignName": "Армавиртелеремонт",
                "Impressions": "941",
                "Clicks": "37",
                "Cost": "100.28",
                "Ctr": "3.9320",
                "AvgCpc": "2.71",
            },
            "not-a-report-row",
        ]

        snapshot_id = save_report_snapshot(
            self.db_path,
            date_from="2026-12-14",
            date_to="2026-12-15",
            rows=source_rows,
            report_name="AI_MEDIA_PRO_Zmeelov_test",
            campaign_ids=["711025225", "711025225"],
            request_id="reports-request-test",
        )

        snapshots = list_report_snapshots(self.db_path, limit=10)
        self.assertEqual(len(snapshots), 1)
        snapshot = snapshots[0]
        self.assertEqual(snapshot["snapshot_id"], snapshot_id)
        self.assertEqual(snapshot["report_name"], "AI_MEDIA_PRO_Zmeelov_test")
        self.assertEqual(snapshot["date_from"], "2026-12-14")
        self.assertEqual(snapshot["date_to"], "2026-12-15")
        self.assertEqual(snapshot["campaign_ids"], ["711025225"])
        self.assertEqual(snapshot["request_id"], "reports-request-test")
        self.assertEqual(snapshot["rows_count"], 2)

        saved_rows = get_report_snapshot_rows(self.db_path, snapshot_id)
        self.assertEqual(len(saved_rows), 2)
        self.assertEqual(saved_rows[0]["report_date"], "2026-12-14")
        self.assertEqual(saved_rows[0]["campaign_id"], "711025225")
        self.assertEqual(saved_rows[0]["impressions"], 1021)
        self.assertEqual(saved_rows[0]["clicks"], 74)
        self.assertAlmostEqual(float(saved_rows[0]["cost"]), 135.59, places=5)
        self.assertEqual(
            saved_rows[0]["raw_data"]["ExtraField"],
            "исходное значение",
        )

    def test_empty_report_still_creates_a_snapshot_without_rows(self):
        snapshot_id = save_report_snapshot(
            self.db_path,
            date_from="2026-12-01",
            date_to="2026-12-01",
            rows=[],
            report_name="empty-report",
        )

        snapshots = list_report_snapshots(self.db_path)
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0]["snapshot_id"], snapshot_id)
        self.assertEqual(snapshots[0]["rows_count"], 0)
        self.assertEqual(get_report_snapshot_rows(self.db_path, snapshot_id), [])

    def test_snapshot_history_limit_is_clamped_to_at_least_one(self):
        save_report_snapshot(
            self.db_path,
            date_from="2026-12-01",
            date_to="2026-12-01",
            rows=[],
            report_name="first",
        )
        save_report_snapshot(
            self.db_path,
            date_from="2026-12-02",
            date_to="2026-12-02",
            rows=[],
            report_name="second",
        )

        result = list_report_snapshots(self.db_path, limit=0)
        self.assertEqual(len(result), 1)
        self.assertIn(result[0]["report_name"], {"first", "second"})

    def test_storage_diagnostic_roundtrip_succeeds_and_cleans_up(self):
        result = test_report_storage(self.db_path)
        self.assertEqual(result["connection"], "ok")
        self.assertEqual(result["write_read"], "ok")
        self.assertEqual(result["cleanup"], "ok")
        self.assertEqual(result["provider"], "sqlite")
        self.assertEqual(list_report_snapshots(self.db_path), [])

    def test_attribute_error_diagnostic_is_specific_but_does_not_expose_values(self):
        secret_like_value = "postgresql://user:password@host/database"
        error = AttributeError(f"'{secret_like_value}' has no attribute 'execute'")
        error.name = "execute"
        error.obj = object()
        message = _safe_storage_error("запись", error)
        self.assertIn("запись", message)
        self.assertIn("execute", message)
        self.assertIn("object", message)
        self.assertNotIn(secret_like_value, message)
        self.assertNotIn("password", message)

    def test_safe_storage_error_includes_source_location_without_sensitive_values(self):
        secret_like_value = "postgresql://user:password@host/database"

        def failing_operation():
            return object().executemany(secret_like_value, [])

        try:
            failing_operation()
        except AttributeError as exc:
            message = _safe_storage_error("создание снимка", exc)
        else:
            self.fail("Expected AttributeError")

        self.assertIn("failing_operation", message)
        self.assertIn("Код:", message)
        self.assertNotIn(secret_like_value, message)
        self.assertNotIn("password", message)

    def test_numeric_normalization_handles_commas_empty_values_and_invalid_values(self):
        self.assertEqual(_number("1 234", integer=True), 1234)
        self.assertEqual(_number("12,345"), "12.345")
        self.assertIsNone(_number(""))
        self.assertIsNone(_number("--"))
        self.assertIsNone(_number("not-a-number"))
        self.assertIsNone(_number("NaN"))


if __name__ == "__main__":
    unittest.main()
