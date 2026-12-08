from __future__ import annotations

from publishing.store import (
    _PostgresConnection,
    get_database_provider,
    test_database_connection,
)


class _FakeCursor:
    def fetchone(self):
        return {"connection_ok": 1}


class _FakeRawConnection:
    def __init__(self):
        self.statements = []

    def execute(self, statement, parameters=()):
        self.statements.append((statement, parameters))
        return _FakeCursor()

    def executemany(self, statement, parameters):
        self.statements.append((statement, list(parameters)))
        return _FakeCursor()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


def test_postgres_wrapper_converts_qmark_parameters_and_begin():
    raw = _FakeRawConnection()
    connection = _PostgresConnection(raw)

    connection.execute(
        "SELECT * FROM publication_jobs WHERE job_id=? AND status=?",
        ("job-1", "planned"),
    )
    connection.execute("BEGIN IMMEDIATE")

    assert raw.statements[0] == (
        "SELECT * FROM publication_jobs WHERE job_id=%s AND status=%s",
        ("job-1", "planned"),
    )
    assert raw.statements[1][0] == "BEGIN"


def test_database_provider_defaults_to_sqlite_when_neon_secret_is_absent(monkeypatch):
    monkeypatch.setattr("publishing.store.get_database_url", lambda: "")
    assert get_database_provider() == "sqlite"
