"""The event history: one row for everything that happens, never changed afterwards.

The timeline in the console and the numbers on the dashboard are read from
here. An event is always written in the same transaction as the change it
describes, so the history and the data cannot disagree.
"""

import json
import sqlite3

from app import db


def record(
    connection: sqlite3.Connection,
    tenant: str,
    ndr_id: str,
    kind: str,
    conversation_id: str | None = None,
    **detail,
) -> None:
    """Add one event. `detail` is whatever is worth knowing about it, stored as JSON."""
    connection.execute(
        "INSERT INTO events (at, tenant, ndr_id, conversation_id, kind, detail) VALUES (?, ?, ?, ?, ?, ?)",
        (db.now(), tenant, ndr_id, conversation_id, kind, json.dumps(detail)),
    )


def timeline(tenant: str, ndr_id: str) -> list[dict]:
    """Everything that happened for one failed delivery, oldest first."""
    with db.transaction() as connection:
        rows = connection.execute(
            "SELECT * FROM events WHERE tenant = ? AND ndr_id = ? ORDER BY id", (tenant, ndr_id)
        ).fetchall()
    return [{**dict(row), "detail": json.loads(row["detail"])} for row in rows]
