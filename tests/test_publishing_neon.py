from __future__ import annotations

from publishing.store import (
    _PostgresConnection,
    create_jobs,
    get_database_provider,
    initialize,
    list_jobs,
    test_database_connection as check_database_connection,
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

def test_sqlite_fallback_still_initializes_and_creates_jobs(tmp_path, monkeypatch):
    from publishing.queue import enqueue_job, initialize_queue, list_due_jobs

    monkeypatch.setattr("publishing.store.get_database_url", lambda: "")
    db_path = tmp_path / "publishing.sqlite3"

    assert check_database_connection(db_path)["provider"] == "sqlite"
    initialize(db_path)
    initialize_queue(db_path)
    job_ids = create_jobs(
        db_path,
        platforms=("telegram",),
        title="Neon migration regression",
        status="planned",
        scheduled_at_utc="2026-01-01T10:00:00+00:00",
        timezone_name="Europe/Moscow",
    )
    enqueue_job(db_path, job_ids[0])
    due = list_due_jobs(db_path, now="2027-01-01T00:00:00+00:00")

    assert len(list_jobs(db_path)) == 1
    assert [job["job_id"] for job in due] == job_ids
