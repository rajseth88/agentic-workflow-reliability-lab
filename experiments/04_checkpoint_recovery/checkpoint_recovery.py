"""Resume pending work using a durable LangGraph checkpoint."""

from typing import TypedDict

from langgraph.graph import END, START, StateGraph


class Request(TypedDict):
    issue_id: str
    operation_id: str


class State(Request, total=False):
    ticket_id: int
    completed: bool


def build_graph(saver, create_ticket, finish):
    def validate(state: State):
        if not state["issue_id"].strip() or not state["operation_id"].strip():
            raise ValueError("Both issue_id and operation_id are required")
        return {"issue_id": state["issue_id"], "operation_id": state["operation_id"]}

    def write_ticket(state: State):
        ticket_id, _ = create_ticket(state["issue_id"], state["operation_id"])
        return {"ticket_id": ticket_id}

    def finalize(state: State):
        finish(state["ticket_id"])
        return {"completed": True}

    graph = StateGraph(State, input_schema=Request)
    graph.add_node("validate", validate)
    graph.add_node("write_ticket", write_ticket)
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "validate")
    graph.add_edge("validate", "write_ticket")
    graph.add_edge("write_ticket", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=saver)
