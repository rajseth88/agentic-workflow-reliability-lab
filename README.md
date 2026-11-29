# Agentic Workflow Reliability Lab

Reproducible experiments exploring reliability challenges in agentic workflows.
The focus is correctness, side effects, state, and failure recovery, not chatbot
capabilities. These are small engineering experiments, not production-ready systems.

## Experiment #1: Idempotent Tool Execution

A workflow can invoke a side-effecting tool more than once because of retries or
repeated execution. Without deduplication, one logical request can create multiple
tickets. `in_memory_demo.py` illustrates this by clearing its deduplication map
before retrying the same operation. This simulates memory loss within one process;
the ticket list remains in memory, and no real process restart occurs.

The durable version uses a caller-supplied **stable operation ID**, comparable to an
idempotency key on a service endpoint. Retries must reuse that ID. A different
operation ID represents a new request, even when the issue ID is unchanged.

`ticket_store.py` enforces `operation_id TEXT NOT NULL UNIQUE` in SQLite. It inserts
first using `ON CONFLICT(operation_id) DO NOTHING`, then reads the stored ticket:

- New operation: create and return `(ticket_id, issue_id)`.
- Matching retry: return the original ticket.
- Different issue ID for the same operation: raise `IdempotencyConflictError`.

Insertion and payload comparison occur within the same connection transaction.
The transaction commits on success or rolls back on an exception; an outer
`contextlib.closing` context then explicitly closes the connection.

LangGraph orchestrates `START -> execute_ticket -> END` and merges the returned
ticket ID into workflow state. Every invocation executes the tool again.
**The SQLite-backed tool, not LangGraph, enforces idempotency.**

## Architecture

```mermaid
flowchart LR
    G["LangGraph workflow"] --> T["Ticket tool: create_ticket"]
    T --> D[("SQLite: UNIQUE operation_id")]
```

The database constraint prevents duplicate operation IDs within one database.
The tool checks that a retry's issue ID matches the stored request. This is
insert-first conflict handling, not an application-level check-then-insert race.

## Reproduce the Experiment

Prerequisites: Python 3.9 or newer with `venv` support and SQLite 3.24.0 or newer
for the UPSERT syntax. The commands below were verified with Python 3.9.6 and SQLite 3.51.0.

From a freshly cloned repository root, using Bash or zsh:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install "langgraph==0.6.11" "pytest==8.4.2"
python experiments/01_idempotency/workflow.py
python -m pytest -q
```

Only LangGraph and pytest are installed explicitly; SQLite is part of Python's
standard library. These direct dependency versions are pinned in the command,
but their transitive dependencies are not locked.

The workflow invokes the same request twice. Both results should contain the same
ticket ID; do not depend on its numeric value when an existing database is present.

Running the workflow creates `experiments/01_idempotency/tickets.db` locally.
Its path is anchored to `ticket_store.py`, not the working directory.
The database and its journal/WAL/SHM files are excluded by `.gitignore`; no database
is required in the clone. The tests use temporary databases and unique operation
IDs, leaving the experiment's local database untouched.

## Verified Behavior

The existing tests in `experiments/01_idempotency/test_workflow.py` verify:

- New operation IDs create distinct, persisted tickets, including for the same issue.
- Sequential LangGraph retries return the same ticket ID and leave one matching row.
- Conflicting issue IDs raise `IdempotencyConflictError`, including through LangGraph,
  and preserve the original ticket for subsequent matching retries.

A clean, database-free copy produced ticket ID `1` twice and pytest reported
**3 passed, 1 warning**. The warning concerns a future LangGraph serializer default.
That macOS run also emitted an `urllib3` compatibility warning because Apple's
Python uses LibreSSL. Prefer an OpenSSL-backed Python distribution for that
dependency; this experiment does not exercise HTTP requests.

## Limitations

- Ticket creation is a local SQLite-backed mock, not an external ticketing API.
- Concurrent invocation and database-lock contention are not tested. Uniqueness
  prevents duplicate rows, but contending requests may fail with a database-lock error.
- No LangGraph checkpointing, workflow crash recovery, or tested crash-window behavior.
- SQLite cannot make independently executed external side effects transactional.
  This experiment provides no exactly-once guarantee for those effects.
- Payload comparison covers only `issue_id`; no broader request schema is modeled.

## Next Experiments

- **Success-then-crash window:** investigate a side effect succeeding before its result
  is durably recorded.
- **Reconciliation and safe retries:** determine prior outcomes before retrying
  uncertain operations.
- **Durable workflow state and recovery:** explore checkpointing and resuming work
  after interruption.
