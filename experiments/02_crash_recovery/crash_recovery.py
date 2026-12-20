"""Simulate a workflow failure after a durable ticket write."""

from typing import TypedDict

from langgraph.graph import END, START, StateGraph


class SimulatedCrash(RuntimeError):
    """The ticket committed before the node could return its result."""


class TicketRequest(TypedDict):
    issue_id: str
    operation_id: str


class WorkflowState(TicketRequest, total=False):
    ticket_id: int


def build_graph(create_ticket, *, crash_after_commit=False):
    def execute_ticket(state: WorkflowState):
        # Experiment 1 commits and closes its connection before returning.
        ticket_id, _ = create_ticket(state["issue_id"], state["operation_id"])
        if crash_after_commit:
            raise SimulatedCrash("Ticket committed before workflow update")
        return {"ticket_id": ticket_id}

    builder = StateGraph(WorkflowState)
    builder.add_node("execute_ticket", execute_ticket)
    builder.add_edge(START, "execute_ticket")
    builder.add_edge("execute_ticket", END)
    return builder.compile()
