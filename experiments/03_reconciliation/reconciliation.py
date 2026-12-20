"""Reconcile a timed-out ticket write before allowing one retry."""

import sqlite3
from contextlib import closing
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph


class Request(TypedDict):
    issue_id: str
    operation_id: str


class State(Request, total=False):
    status: Literal["SUCCESS", "UNKNOWN", "ABSENT"]
    ticket_id: int


def lookup_ticket(db, operation_id):
    """Only a successful read of the initialized store can establish absence."""
    uri = db.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        return conn.execute(
            "SELECT ticket_id, issue_id FROM tickets WHERE operation_id = ?",
            (operation_id,),
        ).fetchone()


def build_graph(create_ticket, lookup):
    def write(state: State):
        try:
            ticket_id, _ = create_ticket(state["issue_id"], state["operation_id"])
        except TimeoutError:
            return {"status": "UNKNOWN"}
        return {"status": "SUCCESS", "ticket_id": ticket_id}

    def reconcile(state: State):
        try:
            ticket = lookup(state["operation_id"])
        except (TimeoutError, sqlite3.OperationalError):
            return {"status": "UNKNOWN"}
        if ticket is None:
            return {"status": "ABSENT"}
        ticket_id, issue_id = ticket
        if issue_id != state["issue_id"]:
            raise ValueError(f"Conflicting issue for operation {state['operation_id']}")
        return {"status": "SUCCESS", "ticket_id": ticket_id}

    graph = StateGraph(State, input_schema=Request)
    graph.add_node("attempt", write)
    graph.add_node("reconcile", reconcile)
    graph.add_node("retry", write)
    graph.add_edge(START, "attempt")
    graph.add_conditional_edges(
        "attempt", lambda state: state["status"],
        {"SUCCESS": END, "UNKNOWN": "reconcile"},
    )
    graph.add_conditional_edges(
        "reconcile", lambda state: state["status"],
        {"SUCCESS": END, "UNKNOWN": END, "ABSENT": "retry"},
    )
    # A second timeout ends this invocation with UNKNOWN.
    graph.add_edge("retry", END)
    return graph.compile()
