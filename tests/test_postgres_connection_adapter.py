from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from publishing.store import _ClosingSQLiteConnection, _PostgresConnection


class _FakeCursor:
    def __init__(self):
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def executemany(self, statement, parameters):
        self.calls.append((statement, list(parameters)))


class _FakePsycopgConnection:
    """Model psycopg 3: execute on Connection, executemany on Cursor only."""

    def __init__(self):
        self.created_cursors = []

    def cursor(self):
        cursor = _FakeCursor()
        self.created_cursors.append(cursor)
        return cursor

    def executemany(self, *args, **kwargs):
        raise AssertionError("psycopg Connection must not receive executemany")


class PostgresConnectionAdapterTests(unittest.TestCase):
    def test_executemany_uses_cursor_and_translates_qmark_placeholders(self):
        raw = _FakePsycopgConnection()
        adapter = _PostgresConnection(raw)

        result = adapter.executemany(
            "INSERT INTO sample (first_value, second_value) VALUES (?, ?)",
            [(1, "one"), (2, "two")],
        )

        self.assertIsNone(result)
        self.assertEqual(len(raw.created_cursors), 1)
        self.assertEqual(
            raw.created_cursors[0].calls,
            [(
                "INSERT INTO sample (first_value, second_value) VALUES (%s, %s)",
                [(1, "one"), (2, "two")],
            )],
        )


class SQLiteConnectionLifecycleTests(unittest.TestCase):
    def test_context_manager_closes_sqlite_connection_after_commit(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Path(temp_dir) / "lifecycle.sqlite3"
            conn = sqlite3.connect(str(database), factory=_ClosingSQLiteConnection)
            with conn:
                conn.execute("CREATE TABLE sample (value INTEGER)")
                conn.execute("INSERT INTO sample (value) VALUES (1)")
            with self.assertRaises(sqlite3.ProgrammingError):
                conn.execute("SELECT 1")


if __name__ == "__main__":
    unittest.main()
