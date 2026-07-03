"""
Connection-hygiene tests for services/db.py.

psycopg2 implicitly opens a transaction on the first statement — even a
SELECT. If a connection goes back to the pool with that transaction still
open (aborted after an error, or idle after a successful read), the next
borrower inherits it: aborted transactions fail every subsequent query with
"current transaction is aborted", and idle-in-transaction reads hold locks
and bloat. These tests assert every connection is returned to the pool with
no open transaction.
"""
import pytest

import services.db as db


class FakeDatabaseError(Exception):
    pass


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = None
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def close(self):
        pass

    def execute(self, query, params=None):
        # psycopg2 semantics: the first statement opens a transaction,
        # and it stays open (aborted) even when the statement fails.
        self.conn.in_transaction = True
        if self.conn.fail_next:
            raise FakeDatabaseError("relation does not exist")
        self.description = [("value",)]
        self._rows = [(42,)]

    def fetchall(self):
        return self._rows


class FakeConnection:
    def __init__(self):
        self.in_transaction = False
        self.fail_next = False

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.in_transaction = False

    def rollback(self):
        self.in_transaction = False


class FakePool:
    def __init__(self, conn):
        self.conn = conn
        self.returned = []

    def getconn(self):
        return self.conn

    def putconn(self, conn):
        # Record the transaction state at the moment of return — that is
        # exactly what the next borrower inherits.
        self.returned.append(conn.in_transaction)


@pytest.fixture
def fake_pool(monkeypatch):
    pool = FakePool(FakeConnection())
    monkeypatch.setattr(db, "_pool", pool)
    return pool


def test_execute_returns_rows_as_dicts(fake_pool):
    rows = db.execute("SELECT 42 AS value")
    assert rows == [{"value": 42}]


def test_failed_query_does_not_return_aborted_connection_to_pool(fake_pool):
    fake_pool.conn.fail_next = True
    with pytest.raises(FakeDatabaseError):
        db.execute("SELECT * FROM missing_table")
    assert fake_pool.returned == [False], (
        "connection went back to the pool with an aborted transaction open — "
        "the next borrower will see 'current transaction is aborted'"
    )


def test_successful_read_does_not_leave_idle_transaction(fake_pool):
    db.execute("SELECT 42 AS value")
    assert fake_pool.returned == [False], (
        "connection went back to the pool idle-in-transaction"
    )


def test_execute_write_failure_returns_clean_connection(fake_pool):
    fake_pool.conn.fail_next = True
    with pytest.raises(FakeDatabaseError):
        db.execute_write("INSERT INTO t VALUES (1)")
    assert fake_pool.returned == [False]


# ---------------------------------------------------------------------------
# FPLDataService has its own pool (services/fpl_data.py) — same hygiene rules.
# ---------------------------------------------------------------------------

@pytest.fixture
def fpl_service_with_fake_pool(monkeypatch):
    from unittest.mock import patch
    pool = FakePool(FakeConnection())
    with patch("services.fpl_data.get_connection_pool", return_value=pool):
        from services.fpl_data import FPLDataService
        service = FPLDataService()
    return service, pool


def test_fpl_service_failed_query_returns_clean_connection(fpl_service_with_fake_pool):
    service, pool = fpl_service_with_fake_pool
    pool.conn.fail_next = True
    with pytest.raises(FakeDatabaseError):
        service.execute_query("SELECT * FROM missing_table")
    assert pool.returned == [False], (
        "connection went back to the pool with an aborted transaction open"
    )


def test_fpl_service_read_does_not_leave_idle_transaction(fpl_service_with_fake_pool):
    service, pool = fpl_service_with_fake_pool
    service.execute_query("SELECT 42 AS value")
    assert pool.returned == [False], (
        "connection went back to the pool idle-in-transaction"
    )


# ---------------------------------------------------------------------------
# captain_score shadow logging borrows from the shared services.db pool — a
# failed INSERT must not hand the aborted transaction to the next borrower.
# ---------------------------------------------------------------------------

def test_captain_score_log_failure_returns_clean_connection(monkeypatch):
    from services.captain_score import CaptainScoreService

    pool = FakePool(FakeConnection())
    pool.conn.fail_next = True
    monkeypatch.setattr("services.captain_score.get_pool", lambda: pool)

    service = CaptainScoreService.__new__(CaptainScoreService)  # skip heavy __init__
    service._log_score("2025-26", 1, 123, 5.0, 5.5, [], {})

    assert pool.returned == [False], (
        "aborted transaction returned to the shared pool by _log_score"
    )
