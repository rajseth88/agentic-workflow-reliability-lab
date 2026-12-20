import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from reconciliation import build_graph, lookup_ticket


@pytest.fixture
def store(tmp_path, monkeypatch):
    sibling = Path(__file__).resolve().parents[1] / "01_idempotency"
    monkeypatch.syspath_prepend(str(sibling))
    import ticket_store

    monkeypatch.setattr(ticket_store, "DB", tmp_path / "tickets.db")
    # Initialize the real schema with an unrelated synthetic operation.
    ticket_store.create_ticket("ISSUE-SEED", "OP-SEED")
    return ticket_store


def test_success_skips_lookup(store):
    def unexpected_lookup(operation):
        pytest.fail("A successful write needs no reconciliation")

    graph = build_graph(store.create_ticket, unexpected_lookup)
    result = graph.invoke({"issue_id": "ISSUE-003", "operation_id": "OP-003"})
    assert result["status"] == "SUCCESS"
    assert lookup_ticket(store.DB, "OP-003") == (result["ticket_id"], "ISSUE-003")


@pytest.mark.parametrize(
    "committed, unavailable, events_expected, status",
    [
        (True, False, ["write", "lookup"], "SUCCESS"),
        (False, False, ["write", "lookup", "write"], "SUCCESS"),
        (True, True, ["write", "lookup"], "UNKNOWN"),
        (False, True, ["write", "lookup"], "UNKNOWN"),
    ],
)
def test_timeout(store, committed, unavailable, events_expected, status):
    events = []

    def write(issue, operation):
        events.append("write")
        assert (issue, operation) == ("ISSUE-003", "OP-003")
        if len(events) == 1:
            if committed:
                store.create_ticket(issue, operation)
            raise TimeoutError
        return store.create_ticket(issue, operation)

    def lookup(operation):
        events.append("lookup")
        assert operation == "OP-003"
        if unavailable:
            raise TimeoutError
        return lookup_ticket(store.DB, operation)

    graph = build_graph(write, lookup)
    result = graph.invoke({"issue_id": "ISSUE-003", "operation_id": "OP-003"})
    assert events == events_expected
    assert result["status"] == status
    with closing(sqlite3.connect(store.DB)) as conn:
        rows = conn.execute(
            "SELECT ticket_id, operation_id FROM tickets WHERE issue_id = ?",
            ("ISSUE-003",),
        ).fetchall()
    if status == "SUCCESS":
        assert rows == [(result["ticket_id"], "OP-003")]
    else:
        assert result.get("ticket_id") is None
        assert len(rows) == int(committed)


def test_retry_timeout_stops(store):
    attempts = []

    def write(issue, operation):
        attempts.append(operation)
        raise TimeoutError

    graph = build_graph(write, lambda op: lookup_ticket(store.DB, op))
    result = graph.invoke({"issue_id": "ISSUE-003", "operation_id": "OP-003"})
    assert result["status"] == "UNKNOWN"
    assert attempts == ["OP-003", "OP-003"]


def test_mismatched_issue_is_rejected(store):
    def write(issue, operation):
        raise TimeoutError

    graph = build_graph(write, lambda op: lookup_ticket(store.DB, op))
    with pytest.raises(ValueError, match="OP-SEED"):
        graph.invoke({"issue_id": "ISSUE-003", "operation_id": "OP-SEED"})


def test_missing_database_is_inconclusive(tmp_path):
    db = tmp_path / "missing.db"
    with pytest.raises(sqlite3.OperationalError):
        lookup_ticket(db, "OP-003")
    assert not db.exists()
