import multiprocessing
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from checkpoint_recovery import build_graph


REQUEST = {"issue_id": "ISSUE-004", "operation_id": "OP-004"}
CONFIG = {"configurable": {"thread_id": "thread-004"}}
CRASH_EXIT = 42


def crash_worker(directory):
    from langgraph.checkpoint.sqlite import SqliteSaver

    # This runs only in the disposable child process.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "01_idempotency"))
    import ticket_store

    ticket_store.DB = directory / "tickets.db"

    def crash_before_completion(ticket_id):
        os._exit(CRASH_EXIT)

    with SqliteSaver.from_conn_string(str(directory / "checkpoints.db")) as saver:
        graph = build_graph(saver, ticket_store.create_ticket, crash_before_completion)
        graph.invoke(REQUEST, CONFIG, durability="sync")


def tickets(directory):
    with closing(sqlite3.connect(directory / "tickets.db")) as conn:
        return conn.execute(
            "SELECT ticket_id, issue_id, operation_id FROM tickets"
        ).fetchall()


def test_resume_after_exception_in_memory():
    saver = InMemorySaver()
    writes = []
    completed = []

    def write(issue, operation):
        writes.append(operation)
        return 7, issue

    def interrupt(ticket_id):
        raise InterruptedError

    graph = build_graph(saver, write, interrupt)
    with pytest.raises(InterruptedError):
        graph.invoke(REQUEST, CONFIG, durability="sync")
    resumed = build_graph(saver, write, completed.append)
    resumed.invoke(None, CONFIG, durability="sync")
    assert writes == [REQUEST["operation_id"]]
    assert completed == [7]


def test_resume_skips_checkpointed_write(tmp_path):
    sqlite_saver = pytest.importorskip(
        "langgraph.checkpoint.sqlite", reason="Install langgraph-checkpoint-sqlite for process recovery"
    )
    child = multiprocessing.get_context("spawn").Process(
        target=crash_worker, args=(tmp_path,)
    )
    child.start()
    child.join(timeout=30)
    if child.is_alive():
        child.terminate()
        child.join()
        pytest.fail("Crash worker timed out")
    assert child.exitcode == CRASH_EXIT
    (original,) = tickets(tmp_path)
    assert original[1:] == (REQUEST["issue_id"], REQUEST["operation_id"])

    def unexpected_write(issue_id, operation_id):
        pytest.fail("Recovery repeated the checkpointed ticket write")

    completed = []
    with sqlite_saver.SqliteSaver.from_conn_string(str(tmp_path / "checkpoints.db")) as saver:
        graph = build_graph(saver, unexpected_write, completed.append)
        pending = graph.get_state(CONFIG)
        assert pending.next == ("finalize",)
        assert pending.values["ticket_id"] == original[0]
        assert "completed" not in pending.values
        result = graph.invoke(None, CONFIG, durability="sync")
        assert result["completed"] is True
        assert graph.get_state(CONFIG).next == ()

    assert completed == [original[0]]
    assert tickets(tmp_path) == [original]
