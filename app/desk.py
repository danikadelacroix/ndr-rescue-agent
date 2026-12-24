"""What the operations desk sees: the list of chats, one chat with its history, and the four numbers.

Everything here only reads, and every query is for one TMS account. What the
desk can change is in app/conversation.py, under "What the desk does".
"""

import json
from datetime import datetime
from statistics import median

from app import db, events

PAGE_SIZE = 50

# The status filter: the name the page asks for, and the chats it means. A chat
# can be in more than one, because an open chat can also be flagged or taken over.
STATUSES = {
    "open": "c.state IN ('open', 'awaiting_confirmation', 'awaiting_pincode')",
    "flagged": "c.flagged IS NOT NULL",
    "taken_over": "c.taken_over_by IS NOT NULL",
    "resolved": "c.state = 'closed'",
    "opted_out": "c.state = 'opted_out'",
}

# Each chat together with the event that was written when it opened, which
# holds why the delivery failed.
CHATS = "FROM conversations c LEFT JOIN events s ON s.conversation_id = c.id AND s.kind = 'started'"
REASON = "json_extract(s.detail, '$.reason_code')"

# Which events are messages, and whose.
MESSAGES = {"message_in": "customer", "reply_out": "assistant", "reminder": "assistant", "desk_reply": "desk"}


def chats(tenant: str | None, status: str | None = None, reason: str | None = None, page: int = 1) -> tuple[list[dict], int]:
    """One page of this account's chats, the most recently active first, and how many match in all."""
    where, values = ["c.tenant = ?"], [tenant]
    if status in STATUSES:
        where.append(STATUSES[status])  # one of our own pieces of SQL, never the text that was asked for
    if reason:
        where.append(f"{REASON} = ?")
        values.append(reason)
    matching = f"{CHATS} WHERE {' AND '.join(where)}"
    with db.transaction() as connection:
        total = connection.execute(f"SELECT COUNT(*) {matching}", values).fetchone()[0]
        rows = connection.execute(
            f"SELECT c.*, {REASON} AS reason_code {matching} ORDER BY c.updated_at DESC, c.id LIMIT ? OFFSET ?",
            (*values, PAGE_SIZE, (max(page, 1) - 1) * PAGE_SIZE),
        ).fetchall()
    return [_chat(row) for row in rows], total


def reasons(tenant: str | None) -> list[str]:
    """Every reason a delivery of this account has failed for. These are what the reason filter offers."""
    with db.transaction() as connection:
        rows = connection.execute(
            f"SELECT DISTINCT {REASON} {CHATS} WHERE c.tenant = ? AND {REASON} IS NOT NULL ORDER BY 1", (tenant,)
        ).fetchall()
    return [row[0] for row in rows]


def chat(tenant: str | None, conversation_id: str) -> dict | None:
    """One chat of this account: its messages, and everything that happened to its delivery. None if there is none."""
    with db.transaction() as connection:
        row = connection.execute(
            f"SELECT c.*, {REASON} AS reason_code {CHATS} WHERE c.tenant = ? AND c.id = ?", (tenant, conversation_id)
        ).fetchone()
    if row is None:
        return None
    timeline = events.timeline(tenant, row["ndr_id"])
    messages = [
        {**event, "from": MESSAGES[event["kind"]]}
        for event in timeline
        if event["conversation_id"] == conversation_id and event["kind"] in MESSAGES
    ]
    return {**_chat(row), "messages": messages, "timeline": timeline}


def numbers(tenant: str | None) -> dict:
    """The four numbers at the top of the console, for one TMS account.

        contacted         failed deliveries we wrote to the customer about
        resolved          of those, the ones with an outcome the TMS has confirmed
        rescued           of the resolved, the ones that are not a return to the seller
        time to resolve   from our first message to the TMS confirming: the middle value

    They are read from the event history, as one row for each failed delivery:
    when its first chat opened, when the TMS last confirmed a write for it, and
    whether that write was a return. An opt-out is a write too, and is left
    out, because it is not an outcome for the delivery.
    """
    with db.transaction() as connection:
        deliveries = connection.execute(
            "SELECT MIN(s.at) AS opened_at, MAX(r.at) AS resolved_at,"
            "       MAX(json_extract(r.detail, '$.action') = 'rto') AS returned"
            " FROM events s LEFT JOIN events r"
            "   ON r.tenant = s.tenant AND r.ndr_id = s.ndr_id AND r.kind = 'step_result'"
            "  AND json_extract(r.detail, '$.result') = 'done' AND json_extract(r.detail, '$.action') != 'opt-out'"
            " WHERE s.tenant = ? AND s.kind = 'started' GROUP BY s.ndr_id",
            (tenant,),
        ).fetchall()
    resolved = [delivery for delivery in deliveries if delivery["resolved_at"]]
    rescued = [delivery for delivery in resolved if not delivery["returned"]]
    minutes = [_minutes_between(delivery["opened_at"], delivery["resolved_at"]) for delivery in resolved]
    return {
        "contacted": len(deliveries),
        "resolved": len(resolved),
        "rescued": len(rescued),
        "rescued_percent": round(100 * len(rescued) / len(deliveries)) if deliveries else None,
        "minutes_to_resolve": median(minutes) if minutes else None,
    }


def _chat(row) -> dict:
    """A row of the conversations table, with the customer's name pulled out of the list of names."""
    names = json.loads(row["names"])
    return {**dict(row), "customer": names[0] if names else ""}


def _minutes_between(earlier: str, later: str) -> float:
    return (datetime.fromisoformat(later) - datetime.fromisoformat(earlier)).total_seconds() / 60
