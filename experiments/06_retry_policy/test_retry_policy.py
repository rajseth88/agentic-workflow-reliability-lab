import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from retry_policy import create_with_retry


REQUEST = ("ISSUE-006", "OP-006")


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "01_idempotency"))
    import ticket_store

    monkeypatch.setattr(ticket_store, "DB", tmp_path / "tickets.db")
    no_wait = SimpleNamespace(connect=lambda db: sqlite3.connect(db, timeout=0))
    monkeypatch.setattr(ticket_store, "sqlite3", no_wait)
    return ticket_store


def test_lock_released_during_backoff(store):
    write = Mock(wraps=store.create_ticket)
    with closing(sqlite3.connect(store.DB)) as holder:
        holder.execute("BEGIN IMMEDIATE")
        pause = Mock(side_effect=lambda delay: holder.rollback())
        result = create_with_retry(write, *REQUEST, sleep=pause, jitter=lambda a, b: b / 2)
        pause.assert_called_once_with(0.025)
        assert write.call_args_list == [call(*REQUEST)] * 2
        rows = holder.execute("SELECT ticket_id, issue_id, operation_id FROM tickets")
        assert rows.fetchall() == [(result[0], *REQUEST)]


def test_persistent_lock_exhausts_budget(store):
    write = Mock(wraps=store.create_ticket)
    pause = Mock()
    jitter = Mock(side_effect=lambda low, high: high)
    with closing(sqlite3.connect(store.DB)) as holder:
        holder.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError) as error:
            create_with_retry(write, *REQUEST, sleep=pause, jitter=jitter)
    assert error.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
    assert write.call_args_list == [call(*REQUEST)] * 4
    assert jitter.call_args_list == [call(0, 0.05), call(0, 0.1), call(0, 0.2)]
    assert pause.call_args_list == [call(0.05), call(0.1), call(0.2)]


def test_conflict_stops_immediately(store):
    store.create_ticket("ISSUE-OTHER", REQUEST[1])
    write = Mock(wraps=store.create_ticket)
    pause = Mock()
    with pytest.raises(store.IdempotencyConflictError):
        create_with_retry(write, *REQUEST, sleep=pause)
    write.assert_called_once_with(*REQUEST)
    pause.assert_not_called()


def test_non_busy_sql_error_stops_immediately():
    write = Mock(side_effect=sqlite3.OperationalError("no such table"))
    pause = Mock()
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        create_with_retry(write, *REQUEST, sleep=pause)
    write.assert_called_once_with(*REQUEST)
    pause.assert_not_called()
