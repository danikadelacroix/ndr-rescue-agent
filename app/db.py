"""The SQLite database: one file on disk.

Each piece of work opens the file, does its reads and writes as one
transaction, and closes it. Either all of that work is saved or none of it is.
"""

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from app import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS outbox (
    id              INTEGER PRIMARY KEY,
    tenant          TEXT NOT NULL,     -- which TMS account: a hash of its API key
    ndr_id          TEXT NOT NULL,
    awb             TEXT NOT NULL,
    step            INTEGER NOT NULL,  -- 1, or 2 for a re-attempt that follows an address fix. 0 for an opt-out
    action          TEXT NOT NULL,     -- reattempt, address, payment-mode, rto or opt-out
    payload         TEXT NOT NULL,     -- the JSON body to send
    idempotency_key TEXT NOT NULL UNIQUE,
    status          TEXT NOT NULL DEFAULT 'pending',  -- pending, done, refused or gave_up
    refusal         TEXT,              -- the TMS's error code, when refused
    created_at      TEXT NOT NULL,
    finished_at     TEXT
);

-- One failed delivery gets one resolution. A second, different write for the
-- same NDR and step cannot be saved, unless the first one was refused.
CREATE UNIQUE INDEX IF NOT EXISTS one_resolution_per_ndr
    ON outbox (tenant, ndr_id, step) WHERE status != 'refused';

-- One row per chat with a customer about one failed delivery.
CREATE TABLE IF NOT EXISTS conversations (
    id            TEXT PRIMARY KEY,
    tenant        TEXT NOT NULL,
    ndr_id        TEXT NOT NULL,
    awb           TEXT NOT NULL,
    state         TEXT NOT NULL DEFAULT 'open',  -- see app/policy.py for the five states
    proposed_date TEXT,              -- what the customer asked for and has not yet confirmed
    proposed_slot TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

-- Everything that happens, one row each, in the order it happened.
CREATE TABLE IF NOT EXISTS events (
    id              INTEGER PRIMARY KEY,
    at              TEXT NOT NULL,
    tenant          TEXT NOT NULL,
    ndr_id          TEXT NOT NULL,
    conversation_id TEXT,            -- empty for outbox work, which belongs to the NDR and not to one chat
    kind            TEXT NOT NULL,   -- started, message_in, model_call, decided, flagged, reply_out, reminder, step_saved,
                                     -- step_result, taken_over, desk_reply or handed_back
    detail          TEXT NOT NULL    -- JSON
);

-- The console reads the history one chat at a time and one delivery at a time.
CREATE INDEX IF NOT EXISTS events_of_a_chat ON events (conversation_id);
CREATE INDEX IF NOT EXISTS events_of_a_delivery ON events (tenant, ndr_id);

-- Events are only ever added. The database refuses to change or delete one.
CREATE TRIGGER IF NOT EXISTS events_cannot_be_changed BEFORE UPDATE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are never changed');
END;
CREATE TRIGGER IF NOT EXISTS events_cannot_be_deleted BEFORE DELETE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are never deleted');
END;

-- The API key of each TMS account that still has work in flight: an open chat
-- or a pending step. Deleted when there is none. See app/keys.py.
CREATE TABLE IF NOT EXISTS tms_keys (
    tenant  TEXT PRIMARY KEY,
    api_key TEXT NOT NULL
);

-- Who is signed in to the console. Only a hash of the token in each browser's cookie is kept. See app/sessions.py.
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    email      TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

-- How many times the language model was called on each day, for the daily cap. See app/model.py.
CREATE TABLE IF NOT EXISTS model_calls (
    day   TEXT PRIMARY KEY,  -- the date in India
    calls INTEGER NOT NULL
);
"""


# Columns added to `conversations` after the first version. A database made
# before them gets them added when the app starts, and keeps its rows.
LATER_COLUMNS = {
    "proposal": "TEXT",  # what was read back: reattempt, address, address_and_reattempt, prepaid or rto
    "line1": "TEXT",  # the new address, exactly as the customer typed it
    "landmark": "TEXT",
    "pincode": "TEXT",
    "refusal": "TEXT",  # why a return was asked for: not_ordered or not_wanted
    "flagged": "TEXT",  # why the operations desk should look at this chat, if it should
    "unclear_replies": "INTEGER NOT NULL DEFAULT 0",  # how many messages could not be understood
    "language": "TEXT NOT NULL DEFAULT 'en'",  # the language replies are written in: en, hinglish, hi or ta
    # What to hide before a model sees a message, as JSON lists: the customer's
    # names, and every address the order or this chat has held. See app/mask.py.
    "names": "TEXT NOT NULL DEFAULT '[]'",
    "places": "TEXT NOT NULL DEFAULT '[]'",
    # For the timer's work on chats nobody is typing in. See the end of app/conversation.py.
    "reminded_at": "TEXT",  # when the one reminder was sent. Empty until then
    "promised_at": "TEXT",  # when the customer was told "we will confirm". Empty once that is done or dropped
    # Who at the operations desk has taken this chat over. Empty while the assistant has it.
    "taken_over_by": "TEXT",
}


def create_tables() -> None:
    """Make the database file and its tables if they are not there yet."""
    Path(config.DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(config.DATABASE_PATH)
    try:
        # Write-ahead log: each commit is one append to a log file beside the database.
        connection.execute("PRAGMA journal_mode=WAL")
        connection.executescript(SCHEMA)
        already_there = {row[1] for row in connection.execute("PRAGMA table_info(conversations)")}
        for column, kind in LATER_COLUMNS.items():
            if column not in already_there:
                connection.execute(f"ALTER TABLE conversations ADD COLUMN {column} {kind}")
        # Before these columns existed, a new delivery day was the only thing ever read back or booked.
        connection.execute(
            "UPDATE conversations SET proposal = 'reattempt'"
            " WHERE proposal IS NULL AND state IN ('closed', 'awaiting_confirmation')"
        )
        connection.commit()
    finally:
        connection.close()


@contextmanager
def transaction():
    """Open the database for one piece of work, and save all of it or none of it."""
    connection = sqlite3.connect(config.DATABASE_PATH, timeout=10, isolation_level=None)
    connection.row_factory = sqlite3.Row
    # Overwrite deleted rows with zeros, so a deleted API key does not stay in the file.
    connection.execute("PRAGMA secure_delete=ON")
    try:
        # IMMEDIATE takes the write lock now, so nobody else can write between
        # a check made in this transaction and the insert that follows it.
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.execute("COMMIT")
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()


def now() -> str:
    """The current time as text, in UTC. Times stored this way sort in time order."""
    return datetime.now(timezone.utc).isoformat()


def empty_the_log() -> None:
    """Move everything from the write-ahead log into the database file and empty the log.

    The log keeps old copies of changed rows. Emptying it removes the last
    copy of an API key that has been deleted.
    """
    connection = sqlite3.connect(config.DATABASE_PATH, timeout=10)
    try:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        connection.close()
