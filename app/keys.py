"""Stored TMS API keys. This is the only file that reads or writes them.

A key belongs to someone else, so it is kept on disk only while it is needed:
while its account has a chat that is still open, or an outbox step that is
still pending. Without it, a chat or a step could not be finished after a
restart.
"""

import sqlite3
from datetime import datetime, timedelta, timezone

from app import db

# A chat nobody has touched for this long no longer keeps its key.
IDLE_CHATS_KEEP_A_KEY_FOR = timedelta(hours=48)


def remember(connection: sqlite3.Connection, tenant: str, api_key: str) -> None:
    connection.execute("INSERT OR REPLACE INTO tms_keys (tenant, api_key) VALUES (?, ?)", (tenant, api_key))


def get(tenant: str) -> str | None:
    """The stored key for a TMS account, or None if it has been deleted."""
    with db.transaction() as connection:
        row = connection.execute("SELECT api_key FROM tms_keys WHERE tenant = ?", (tenant,)).fetchone()
    return row["api_key"] if row else None


def forget_unneeded(connection: sqlite3.Connection, now: datetime | None = None) -> None:
    """Delete every key whose account has no pending step and no open chat still in use."""
    idle_since = ((now or datetime.now(timezone.utc)) - IDLE_CHATS_KEEP_A_KEY_FOR).isoformat()
    connection.execute(
        "DELETE FROM tms_keys"
        " WHERE NOT EXISTS (SELECT 1 FROM outbox"
        "                   WHERE outbox.tenant = tms_keys.tenant AND outbox.status = 'pending')"
        "   AND NOT EXISTS (SELECT 1 FROM conversations"
        "                   WHERE conversations.tenant = tms_keys.tenant"
        "                     AND conversations.state NOT IN ('closed', 'opted_out')"
        "                     AND conversations.updated_at > ?)",
        (idle_since,),
    )
