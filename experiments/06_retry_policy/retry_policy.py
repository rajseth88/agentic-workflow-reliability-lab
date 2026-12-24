"""Bounded retries for an idempotent SQLite ticket write."""

import random
import sqlite3
import time


def create_with_retry(create_ticket, issue_id, operation_id, *,
                      sleep=time.sleep, jitter=random.uniform):
    """Allow four attempts with full jitter over 50, 100 and 200 ms windows."""
    for attempt in range(4):
        try:
            return create_ticket(issue_id, operation_id)
        except sqlite3.OperationalError as exc:
            code = getattr(exc, "sqlite_errorcode", None)
            # Extended SQLite result codes carry the primary code in the low byte.
            if code is None or (code & 0xff) != sqlite3.SQLITE_BUSY or attempt == 3:
                raise
            sleep(jitter(0, 0.05 * 2**attempt))
