"""The outbox: every change to the TMS is saved here first, then sent.

Why: the TMS can carry out a write and lose the answer, and this app can stop
at any moment. A saved step with a fixed idempotency key can always be sent
again, and the TMS acts on a key only once. So a confirmed change is never
lost and never made twice.

A step is in one of four states:
    pending   saved, no clear answer from the TMS yet
    done      the TMS confirmed it
    refused   the TMS said no (a 4xx)
    gave_up   still no clear answer after 48 hours
"""

import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Callable

from app import db, events, keys
from app.tms import TmsClient, TmsRejected, TmsUnavailable

GIVE_UP_AFTER = timedelta(hours=48)
# An opt-out is not a resolution. It has its own step number, so it can be
# saved whether or not the NDR already has one.
OPT_OUT_STEP = 0

# Steps this process is sending right now, so two threads never send the same one at once.
_being_sent: set[int] = set()
_being_sent_lock = threading.Lock()


class AlreadyResolved(Exception):
    """This failed delivery already has a different resolution saved."""


def idempotency_key(tenant: str, ndr_id: str, action: str, payload: dict) -> str:
    """The same account, NDR, action and payload always give the same key.

    The key is built from what the write says, not from who asked for it. So
    two conversations about one NDR that ask for the same thing share a key,
    and a changed date or slot gives a new one.
    """
    text = json.dumps([tenant, ndr_id, action, payload], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def submit(tms: TmsClient, ndr_id: str, awb: str, action: str, payload: dict, step: int = 1) -> str:
    """Save one confirmed change, send it, and return the step's status.

    Asking for the same change again finds the saved step. It never adds a
    second one. Raises AlreadyResolved if this NDR has a different change saved.
    """
    row = _save(tms, ndr_id, awb, action, payload, step)
    if row["status"] == "pending":
        return send(row, tms)
    return row["status"]


def status_of(tenant: str, ndr_id: str, action: str, payload: dict) -> str | None:
    """The status of this change if it was ever saved. None if it was not. Nothing is sent."""
    key = idempotency_key(tenant, ndr_id, action, payload)
    with db.transaction() as connection:
        saved = connection.execute("SELECT status FROM outbox WHERE idempotency_key = ?", (key,)).fetchone()
    return saved["status"] if saved else None


def _save(tms: TmsClient, ndr_id: str, awb: str, action: str, payload: dict, step: int) -> sqlite3.Row:
    """Write the step to the database, before anything is sent to the TMS."""
    key = idempotency_key(tms.tenant, ndr_id, action, payload)
    with db.transaction() as connection:
        saved = connection.execute("SELECT * FROM outbox WHERE idempotency_key = ?", (key,)).fetchone()
        if saved is not None:
            return saved
        try:
            connection.execute(
                "INSERT INTO outbox (tenant, ndr_id, awb, step, action, payload, idempotency_key, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (tms.tenant, ndr_id, awb, step, action, json.dumps(payload), key, _now().isoformat()),
            )
        except sqlite3.IntegrityError:
            # The rule one_resolution_per_ndr in the database said no.
            raise AlreadyResolved(ndr_id) from None
        # The key is needed to send this step, also after a restart.
        keys.remember(connection, tms.tenant, tms.api_key)
        events.record(connection, tms.tenant, ndr_id, "step_saved", action=action, payload=payload)
        return connection.execute("SELECT * FROM outbox WHERE idempotency_key = ?", (key,)).fetchone()


def send(row: sqlite3.Row, tms: TmsClient) -> str:
    """Send one saved step to the TMS and record the answer. Returns the step's status."""
    with _being_sent_lock:
        if row["id"] in _being_sent:
            return "pending"
        _being_sent.add(row["id"])
    try:
        tms.write(row["awb"], row["action"], json.loads(row["payload"]), row["idempotency_key"])
    except TmsRejected as refusal:
        return _finish(row, "refused", refusal.code)
    except TmsUnavailable:
        return _still_pending(row)
    else:
        return _finish(row, "done")
    finally:
        with _being_sent_lock:
            _being_sent.discard(row["id"])


def _still_pending(row: sqlite3.Row) -> str:
    """No clear answer. The step stays saved and is sent again later with the same key."""
    with db.transaction() as connection:
        events.record(connection, row["tenant"], row["ndr_id"], "step_result", action=row["action"], result="no_answer")
    return "pending"


def _finish(row: sqlite3.Row, status: str, refusal: str | None = None) -> str:
    with db.transaction() as connection:
        connection.execute(
            "UPDATE outbox SET status = ?, refusal = ?, finished_at = ? WHERE id = ?",
            (status, refusal, _now().isoformat(), row["id"]),
        )
        result = {"action": row["action"], "result": status, "refusal": refusal}
        events.record(connection, row["tenant"], row["ndr_id"], "step_result", **result)
        keys.forget_unneeded(connection)
    return status


def send_pending(make_client: Callable[[str], TmsClient], now: datetime | None = None) -> None:
    """Send every saved step that still has no clear answer.

    Runs when the app starts and then on a timer. This is what finishes a step
    whose answer was lost, or one that was saved just before the app stopped.
    """
    now = now or _now()
    with db.transaction() as connection:
        rows = connection.execute("SELECT * FROM outbox WHERE status = 'pending' ORDER BY id").fetchall()
    for row in rows:
        if now - datetime.fromisoformat(row["created_at"]) > GIVE_UP_AFTER:
            _finish(row, "gave_up")
            continue
        api_key = keys.get(row["tenant"])
        if api_key is None:
            continue  # nothing to send it with
        tms = make_client(api_key)
        try:
            send(row, tms)
        finally:
            tms.close()


def _now() -> datetime:
    return datetime.now(timezone.utc)
