import sqlite3
from contextlib import closing
from pathlib import Path

import pytest


def committed_tickets(db):
    # A separate connection only sees committed changes.
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(
            "SELECT ticket_id, issue_id, operation_id FROM tickets"
        ).fetchall()


def test_replay_after_commit_keeps_one_ticket(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "01_idempotency"))
    import ticket_store
    from crash_recovery import SimulatedCrash, build_graph

    db = tmp_path / "tickets.db"
    monkeypatch.setattr(ticket_store, "DB", db)
    request = {"issue_id": "ISSUE-002", "operation_id": "OP-REPLAY-002"}

    first = build_graph(ticket_store.create_ticket, crash_after_commit=True)
    with pytest.raises(SimulatedCrash):
        first.invoke(request.copy())

    (original,) = committed_tickets(db)
    assert original[1:] == (request["issue_id"], request["operation_id"])

    # Replay from the original input, with no workflow state from the failed run.
    replay = build_graph(ticket_store.create_ticket)
    result = replay.invoke(request.copy())
    assert result["ticket_id"] == original[0]
    assert committed_tickets(db) == [original]
