import sqlite3
from contextlib import closing
from pathlib import Path

DB = Path(__file__).resolve().with_name("tickets.db")


class IdempotencyConflictError(ValueError):
    """An operation ID was reused for a different issue."""


def create_ticket(issue_id, operation_id):
    with closing(sqlite3.connect(DB)) as conn, conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tickets (
                ticket_id INTEGER PRIMARY KEY AUTOINCREMENT,
                issue_id TEXT NOT NULL,
                operation_id TEXT NOT NULL UNIQUE
            )
        """)

        conn.execute("""
            INSERT INTO tickets
                (issue_id, operation_id)
            VALUES (?, ?)
            ON CONFLICT(operation_id) DO NOTHING
        """, (issue_id, operation_id))

        ticket = conn.execute("""
            SELECT ticket_id, issue_id
            FROM tickets
            WHERE operation_id = ?
        """, (operation_id,)).fetchone()

        if ticket[1] != issue_id:
            raise IdempotencyConflictError(
                f"Operation {operation_id!r} already belongs to issue {ticket[1]!r}, "
                f"not {issue_id!r}."
            )

        return ticket


if __name__ == "__main__":
    print(create_ticket("ISSUE-123", "OP-001"))
    print(create_ticket("ISSUE-123", "OP-001"))
