import multiprocessing
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import Mock

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from approval import build_graph


REQUEST = {"issue_id": "ISSUE-007", "operation_id": "OP-007"}
CONFIG = {"configurable": {"thread_id": "review-007"}}


@pytest.fixture
def write(tmp_path, monkeypatch):
    sibling = Path(__file__).resolve().parents[1] / "01_idempotency"
    monkeypatch.syspath_prepend(str(sibling))
    import ticket_store

    monkeypatch.setattr(ticket_store, "DB", tmp_path / "tickets.db")
    return Mock(wraps=ticket_store.create_ticket)


@contextmanager
def workflow(directory, write):
    with SqliteSaver.from_conn_string(str(directory / "review.db")) as saver:
        yield build_graph(saver, write)


def pause(directory, write):
    with workflow(directory, write) as graph:
        result = graph.invoke(REQUEST, CONFIG, durability="sync")
        assert result["status"] == "PENDING"
        (prompt,) = result["__interrupt__"]
        assert prompt.value == {"message": "Approve ticket creation?", **REQUEST}
        write.assert_not_called()


def assert_one_ticket(directory, ticket_id):
    with closing(sqlite3.connect(directory / "tickets.db")) as conn:
        rows = conn.execute("SELECT ticket_id, issue_id, operation_id FROM tickets")
        assert rows.fetchall() == [(ticket_id, "ISSUE-007", "OP-007")]


def test_waits_before_writing(tmp_path, write):
    pause(tmp_path, write)
    assert not (tmp_path / "tickets.db").exists()


def test_approval_creates_one_ticket(tmp_path, write):
    pause(tmp_path, write)
    with workflow(tmp_path, write) as graph:
        result = graph.invoke(Command(resume="approved"), CONFIG)
        assert result["status"] == "CREATED"
        write.assert_called_once_with("ISSUE-007", "OP-007")
        assert_one_ticket(tmp_path, result["ticket_id"])


@pytest.mark.parametrize("decision,status", [
    ("rejected", "REJECTED"), ("yes", "INVALID"), (True, "INVALID"),
])
def test_unapproved_decision_ends_without_writing(tmp_path, write, decision, status):
    pause(tmp_path, write)
    with workflow(tmp_path, write) as graph:
        result = graph.invoke(Command(resume=decision), CONFIG)
        assert result["status"] == status
        assert graph.get_state(CONFIG).next == ()
    write.assert_not_called()
    assert not (tmp_path / "tickets.db").exists()


def pause_in_child(directory):
    pause(directory, Mock(side_effect=AssertionError("Premature write")))


def test_late_approval_cannot_reverse_rejection(tmp_path, write):
    pause(tmp_path, write)
    with workflow(tmp_path, write) as graph:
        graph.invoke(Command(resume="rejected"), CONFIG)
        graph.invoke(Command(resume="approved"), CONFIG)
        assert graph.get_state(CONFIG).values["status"] == "REJECTED"
        write.assert_not_called()


def test_pending_review_survives_process_restart(tmp_path, write):
    child = multiprocessing.get_context("spawn").Process(
        target=pause_in_child, args=(tmp_path,)
    )
    child.start()
    child.join(timeout=30)
    if child.is_alive():
        child.terminate()
        child.join()
        pytest.fail("Review worker timed out")
    assert child.exitcode == 0
    with workflow(tmp_path, write) as graph:
        assert graph.get_state(CONFIG).next == ("review",)
        result = graph.invoke(Command(resume="approved"), CONFIG)
        assert_one_ticket(tmp_path, result["ticket_id"])


def test_duplicate_approval_does_not_repeat_write(tmp_path, write):
    pause(tmp_path, write)
    with workflow(tmp_path, write) as graph:
        result = graph.invoke(Command(resume="approved"), CONFIG)
        graph.invoke(Command(resume="approved"), CONFIG)
        write.assert_called_once_with("ISSUE-007", "OP-007")
        assert_one_ticket(tmp_path, result["ticket_id"])
