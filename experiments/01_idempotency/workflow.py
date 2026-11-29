from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from ticket_store import create_ticket


class WorkflowState(TypedDict):
    issue_id: str
    operation_id: str
    ticket_id: int


def execute_ticket(state: WorkflowState):
    ticket_id, _ = create_ticket(
        state["issue_id"],
        state["operation_id"]
    )
    return {"ticket_id": ticket_id}


builder = StateGraph(WorkflowState)
builder.add_node("execute_ticket", execute_ticket)

builder.add_edge(START, "execute_ticket")
builder.add_edge("execute_ticket", END)

graph = builder.compile()


if __name__ == "__main__":
    request = {
        "issue_id": "ISSUE-123",
        "operation_id": "OP-LG-001"
    }

    print(graph.invoke(request))
    print(graph.invoke(request))
