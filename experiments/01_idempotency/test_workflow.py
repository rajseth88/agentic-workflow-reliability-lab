import sqlite3
import uuid
from contextlib import closing

import pytest

import ticket_store
from workflow import graph


def test_new_operations_create_distinct_tickets(tmp_path, monkeypatch):
    monkeypatch.setattr(ticket_store, "DB", tmp_path / "tickets.db")
    first_operation = str(uuid.uuid4())
    second_operation = str(uuid.uuid4())

    first = ticket_store.create_ticket("ISSUE-123", first_operation)
    second = ticket_store.create_ticket("ISSUE-123", second_operation)

    assert first[0] != second[0]
    assert first[1] == second[1] == "ISSUE-123"

    with closing(sqlite3.connect(ticket_store.DB)) as conn, conn:
        rows = conn.execute(
            "SELECT ticket_id, issue_id, operation_id FROM tickets"
        ).fetchall()

    assert set(rows) == {
        (*first, first_operation),
        (*second, second_operation),
    }


def test_duplicate_execution(tmp_path, monkeypatch):
    monkeypatch.setattr(ticket_store, "DB", tmp_path / "tickets.db")
    operation_id = str(uuid.uuid4())

    request = {
        "issue_id": "ISSUE-123",
        "operation_id": operation_id
    }

    first = graph.invoke(request)
    second = graph.invoke(request)

    assert first["ticket_id"] == second["ticket_id"]

    with closing(sqlite3.connect(ticket_store.DB)) as conn, conn:
        count = conn.execute(
            """
            SELECT COUNT(*)
            FROM tickets
            WHERE operation_id = ?
            """,
            (operation_id,)
        ).fetchone()[0]

    assert count == 1


def test_conflicting_operation_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(ticket_store, "DB", tmp_path / "tickets.db")
    operation_id = str(uuid.uuid4())
    original = ticket_store.create_ticket("ISSUE-123", operation_id)

    with pytest.raises(ValueError) as conflict:
        ticket_store.create_ticket("ISSUE-999", operation_id)

    assert isinstance(conflict.value, ticket_store.IdempotencyConflictError)
    message = str(conflict.value)
    assert operation_id in message
    assert "ISSUE-123" in message
    assert "ISSUE-999" in message

    with pytest.raises(ticket_store.IdempotencyConflictError):
        graph.invoke({"issue_id": "ISSUE-999", "operation_id": operation_id})

    assert ticket_store.create_ticket("ISSUE-123", operation_id) == original
    with closing(sqlite3.connect(ticket_store.DB)) as conn, conn:
        rows = conn.execute(
            "SELECT ticket_id, issue_id FROM tickets WHERE operation_id = ?",
            (operation_id,)
        ).fetchall()

    assert rows == [original]
