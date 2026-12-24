import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace

import pytest


@pytest.fixture
def store(tmp_path, monkeypatch):
    sibling = Path(__file__).resolve().parents[1] / "01_idempotency"
    monkeypatch.syspath_prepend(str(sibling))
    import ticket_store

    monkeypatch.setattr(ticket_store, "DB", tmp_path / "tickets.db")
    return ticket_store


def committed_rows(store):
    with closing(sqlite3.connect(store.DB)) as conn:
        return conn.execute(
            "SELECT ticket_id, issue_id, operation_id FROM tickets"
        ).fetchall()


def test_concurrent_duplicate_returns_one_ticket(store):
    ready = Barrier(2, timeout=10)

    def worker():
        ready.wait()
        return store.create_ticket("ISSUE-005", "OP-005")

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker) for _ in range(2)]
        first, second = (future.result() for future in futures)

    assert first == second
    assert committed_rows(store) == [(first[0], "ISSUE-005", "OP-005")]


def test_locked_duplicate_preserves_original(store, monkeypatch):
    original = store.create_ticket("ISSUE-005", "OP-005")
    # Make contention deterministic without waiting for SQLite's default timeout.
    with closing(sqlite3.connect(store.DB)) as holder, monkeypatch.context() as patch:
        holder.execute("BEGIN IMMEDIATE")
        no_wait = SimpleNamespace(connect=lambda db: sqlite3.connect(db, timeout=0))
        patch.setattr(store, "sqlite3", no_wait)
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            store.create_ticket("ISSUE-005", "OP-005")

    assert committed_rows(store) == [(*original, "OP-005")]
    assert store.create_ticket("ISSUE-005", "OP-005") == original
    assert committed_rows(store) == [(*original, "OP-005")]
