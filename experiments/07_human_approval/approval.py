"""Gate a synthetic ticket write on an explicit LangGraph resume decision."""

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt


class Request(TypedDict):
    issue_id: str
    operation_id: str


class State(Request, total=False):
    status: str
    ticket_id: int


def build_graph(saver, create_ticket):
    def validate(state: State):
        if not state["issue_id"].strip() or not state["operation_id"].strip():
            raise ValueError("Both issue_id and operation_id are required")
        return {"status": "PENDING"}

    def review(state: State):
        # LangGraph restarts this node on resume. Keep it free of writes.
        decision = interrupt({
            "message": "Approve ticket creation?",
            "issue_id": state["issue_id"],
            "operation_id": state["operation_id"],
        })
        if decision == "approved":
            return {"status": "APPROVED"}
        if decision == "rejected":
            return {"status": "REJECTED"}
        return {"status": "INVALID"}

    def write(state: State):
        ticket_id, _ = create_ticket(state["issue_id"], state["operation_id"])
        return {"status": "CREATED", "ticket_id": ticket_id}

    graph = StateGraph(State, input_schema=Request)
    graph.add_node("validate", validate)
    graph.add_node("review", review)
    graph.add_node("write", write)
    graph.add_edge(START, "validate")
    graph.add_edge("validate", "review")
    graph.add_conditional_edges(
        "review", lambda state: state["status"],
        {"APPROVED": "write", "REJECTED": END, "INVALID": END},
    )
    graph.add_edge("write", END)
    return graph.compile(checkpointer=saver)
