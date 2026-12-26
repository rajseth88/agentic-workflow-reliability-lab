# Agentic Workflow Reliability Lab

**These are workflow reliability tests. They make no LLM calls.** LangGraph
coordinates Python functions, and SQLite stores synthetic tickets and workflow
checkpoints. No model API keys or paid inference are required.

Each experiment includes a scenario diagram. When adding a workflow, include
its decision or failure point, recovery path, and expected outcome.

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

### Scenario

```mermaid
flowchart LR
    A["Create ticket for OP-001"] --> B["SQLite commits one ticket"]
    B --> C["Repeat request with OP-001"]
    C --> D["Unique operation ID blocks duplicate insert"]
    D --> E["Return original ticket ID · one row"]
```

The database constraint prevents duplicate operation IDs within one database.
The tool checks that a retry's issue ID matches the stored request. This is
insert-first conflict handling, not an application-level check-then-insert race.

## Setup and run Experiment #1

Prerequisites: Python 3.9 or newer with `venv` support and SQLite 3.24.0 or newer
for the UPSERT syntax. The commands below were verified with Python 3.9.6 and SQLite 3.51.0.

From a freshly cloned repository root, using Bash or zsh:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install "langgraph==0.6.11" "pytest==8.4.2"
python experiments/01_idempotency/workflow.py
python -m pytest -q experiments/01_idempotency
```

Experiments 1–3 and 5 use the dependencies above and Python's built-in SQLite support.
For Experiments 4 and 7 or the full suite, also install the SQLite checkpointer
in the same virtual environment (Python 3.12 recommended).

```bash
python -m pip install "langgraph==0.6.11" "langgraph-checkpoint==3.0.1" "langgraph-checkpoint-sqlite>=3,<4"
```

The workflow invokes the same request twice. Both results should contain the same
ticket ID; do not depend on its numeric value when an existing database is present.

Running the workflow creates `experiments/01_idempotency/tickets.db` locally.
Its path is anchored to `ticket_store.py`, not the working directory.
The database and its journal/WAL/SHM files are excluded by `.gitignore`; no database
is required in the clone. The tests use temporary databases and unique operation
IDs, leaving the experiment's local database untouched.

## Experiment #1 verified behavior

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

## Experiment #2 — Success-Then-Crash and Safe Replay

```mermaid
flowchart TD
    A["Create ticket"] --> B["SQLite commits ticket"]
    B --> C["Crash before the node returns its ticket ID"]
    C --> D["Start a fresh graph with the same operation ID"]
    D --> E["Call create_ticket again"]
    E --> F["Recover original ID · one committed ticket"]
```

**Invariant** — After a successful mock-ticket commit, a workflow crash and
replay of the same logical operation must leave exactly one committed ticket
with the original ticket ID.

In `experiments/02_crash_recovery/crash_recovery.py`, the LangGraph node calls
Experiment #1's `create_ticket`. SQLite commits before the call returns.
With `crash_after_commit=True`, the node then raises `SimulatedCrash` before
it can return the ticket ID to LangGraph.

`test_crash_recovery.py` uses a temporary database and synthetic input.
It opens a separate SQLite connection after the exception and checks that
exactly one ticket exists for the request. It then builds a fresh graph and
replays the same `issue_id` and `operation_id`. The store's unique constraint
prevents a duplicate insert. The test checks both the returned ticket ID and
the full contents of the table against the original row.

From the repository root, use the environment configured above to run
Experiment #2 alone or all experiments together.

```bash
python -m pytest -q experiments/02_crash_recovery
python -m pytest -q experiments
```

## Experiment #3 — Unknown outcomes and explicit reconciliation

```mermaid
flowchart TD
    A["Attempt ticket creation"] -->|Success| B["Return ticket ID"]
    A -->|Timeout| C{"Look up operation ID"}
    C -->|Matching ticket| B
    C -->|Different issue| D["Reject conflict"]
    C -->|Confirmed absent| E["Retry once with the same operation ID"]
    C -->|Lookup failed| F["Stop with UNKNOWN"]
    E -->|Timeout| F
    E -->|Success| B
```

Experiment #2 replays the write directly. Here a timeout triggers a read
before the workflow decides whether to write again. The tests simulate a
timeout either before a write starts or after it commits. Both look identical
to the caller.

| Observation | LangGraph decision |
| --- | --- |
| Write returns normally | Return `SUCCESS` without a lookup |
| Lookup finds a matching ticket | Return `SUCCESS` with its ID and skip the retry |
| Lookup finds a different issue for the same operation | Raise a conflict error |
| Lookup confirms absence | Retry once with the original operation ID |
| Lookup fails or the retry times out | End with `UNKNOWN` and leave recovery to the caller |

The read uses a separate, read-only connection to the initialized SQLite
store. A missing database cannot establish absence. In this synchronous
simulation no original write remains in flight. An eventually consistent
service could return an empty result while a write is still pending.
The unique operation ID remains the duplicate protection.

Run `python -m pytest -q experiments/03_reconciliation` to check the call
sequence, returned outcomes, and database contents using synthetic tickets.
The graph has no durable resume mechanism. A new invocation starts a new
write attempt, so callers should avoid automatically resubmitting `UNKNOWN`.

## Experiment #4 — Durable checkpoints and restart recovery

```mermaid
flowchart TD
    A["Validate request"] --> B["Commit ticket in tickets.db"]
    B --> C["Save ticket ID and pending step in checkpoints.db"]
    C --> D["Child process exits during finalization"]
    D --> E["Rebuild graph and reopen the same checkpoint database"]
    E --> F["Resume with the same thread_id and no new input"]
    F --> G["Finish pending work · no second ticket call"]
```

**Invariant** — Once the ticket step is checkpointed, recovery must finish
the pending step without calling the ticket tool again.

A fast in-memory test checks the resume path after an exception. The separate
process recovery test requires the SQLite checkpointer and is skipped when
that package is missing. Only the process test exercises durable recovery.

The process test starts a disposable child process. With `durability="sync"`,
LangGraph persists the completed step before starting the next one. The child
exits abruptly as it enters `finalize`. The parent opens a new `SqliteSaver`,
checks that only `finalize` is pending, then calls `graph.invoke(None, config)`.
The recovered graph fails the test if it attempts another write. A separate
query checks that the original ticket remains the only row.

The `thread_id` identifies the workflow history. The `operation_id` identifies
the ticket write. A crash between ticket commit and checkpoint persistence
can still require the idempotent replay shown in Experiment #2.

Run `python -m pytest -q experiments/04_checkpoint_recovery` from the repository
root after installing the SQLite checkpointer.

## Experiment #5 — Concurrent duplicate execution

```mermaid
flowchart TD
    A["Two workers wait at a barrier"] --> B["Worker A submits OP-005"]
    A --> C["Worker B submits OP-005"]
    B --> D["SQLite serializes the writes"]
    C --> D
    D --> E["First insert commits one ticket"]
    E --> F["Duplicate insert skips the existing operation ID"]
    F --> G["Both workers return the same ticket ID"]
```

**Invariant** — Two successful calls for the same operation and issue must
return the same ticket and leave exactly one committed row.

Both threads call Experiment #1's unchanged ticket tool using separate
connections to the same temporary database. The barrier synchronizes their
start. The scheduler still determines how much the writes overlap. A third
connection reads the entire table after both workers finish.

A second test holds a write lock with `BEGIN IMMEDIATE` and sets the duplicate
call's SQLite timeout to zero. That call fails immediately. After the lock
is released, the test verifies the original row, retries with the same ID,
and checks that the row remains unchanged. Duplicate protection can hold
even when a caller cannot complete its request.

Run `python -m pytest -q experiments/05_concurrency` from the repository root.

## Experiment #6 — Bounded retries with exponential backoff

```mermaid
flowchart TD
    A["Attempt ticket write"] -->|Success| B["Return ticket"]
    A -->|Error| C{"SQLite busy?"}
    C -->|No| D["Propagate error"]
    C -->|Yes| E{"Attempts left?"}
    E -->|No| D
    E -->|Yes| F["Wait with jitter and reuse the operation ID"]
    F --> A
```

Experiment #5 showed that a writer can encounter a busy database. Here
`create_with_retry` wraps the same ticket tool and allows **four attempts
total**. Only SQLite errors with primary code `SQLITE_BUSY` qualify. Conflicts
and unclassified errors propagate immediately. Use Python 3.11 or later for
SQLite exception codes.

Each retry waits a random duration from zero up to 50, 100, then 200 ms.
This spreads out competing retries. SQLite's own lock wait is separate,
so these delays do not bound total elapsed time.

The tests hold real SQLite locks and set the writer's lock timeout to zero.
An injected wait function releases the lock for the recovery case or leaves
it held for the exhaustion case. The tests check the calls and delays without
sleeping. Run `python -m pytest -q experiments/06_retry_policy`.

## Experiment #7 — Human-in-the-loop approval

```mermaid
flowchart TD
    A["Validate synthetic request"] --> B["Checkpoint pending review"]
    B --> C["Pause and display issue ID and operation ID"]
    C --> D{"Resume the same thread"}
    D -->|approved| E["Call the idempotent ticket tool"]
    E --> F["One committed ticket"]
    D -->|rejected| G["End without a ticket"]
    D -->|Invalid decision| H["End without a ticket"]
```

**Invariant** — The ticket tool may run only after explicit approval.
Replaying an approval on the completed thread must leave one ticket.

The review node calls `interrupt()` with the request details. LangGraph
restarts that node on resume, so the write lives in a separate downstream
node. Only the exact string `approved` routes to it. Rejection and invalid
input end the review. Use a fresh thread ID for each new review.

```python
from langgraph.types import Command

config = {"configurable": {"thread_id": "review-007"}}
request = {"issue_id": "ISSUE-007", "operation_id": "OP-007"}
pending = graph.invoke(request, config, durability="sync")
# After the reviewer approves the displayed request:
result = graph.invoke(Command(resume="approved"), config)
```

Run `python -m pytest -q experiments/07_human_approval` to exercise the
SQLite-backed graph. One test pauses in a child process and resumes in the
parent. The tests simulate reviewer input and sequential duplicate submissions.
They do not authenticate reviewers or arbitrate simultaneous decisions.

## Limitations

- Ticket creation is a local SQLite-backed mock, not an external ticketing API.
- Experiment #5 covers two local threads and a controlled write lock.
  It does not measure sustained load or contention across machines.
- Experiment #2 simulates a crash with an exception in the same process.
  The caller must retain the original request for replay. Experiment #4
  explicitly initiates recovery from another process. It does not implement
  automatic process supervision.
- SQLite cannot make independently executed external side effects transactional.
  This experiment provides no exactly-once guarantee for those effects.
- Payload comparison covers only `issue_id`; no broader request schema is modeled.
