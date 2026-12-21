"""One conversation with one customer about one failed delivery."""

import hashlib
import json
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from app import replies
from app.tms import TmsClient, TmsRejected, TmsUnavailable

IST = timezone(timedelta(hours=5, minutes=30))

# Longest phrase first, so "day after tomorrow" is not read as "tomorrow".
DAY_WORDS = {"day after tomorrow": 2, "tomorrow": 1, "today": 0}
SLOT_WORDS = ("morning", "afternoon", "evening")
YES_WORDS = {"yes", "yes correct", "correct"}
NO_WORDS = {"no", "no wrong", "wrong"}


@dataclass
class Conversation:
    id: str
    awb: str
    ndr_id: str
    tms: TmsClient | None
    state: str = "open"  # open -> awaiting_confirmation -> closed
    proposed_date: date | None = None
    proposed_slot: str | None = None
    # Messages for one conversation are handled one at a time, in order.
    lock: threading.Lock = field(default_factory=threading.Lock)


def start(ndr: dict, tms: TmsClient) -> tuple[Conversation, list[str]]:
    """Open a conversation for one failed delivery and return the first message."""
    conversation = Conversation(id=uuid.uuid4().hex, awb=ndr["awb"], ndr_id=ndr["ndr_id"], tms=tms)
    opener = replies.OPENER.format(
        name=ndr["customer"]["name"],
        brand=ndr["brand"],
        item=ndr["items"][0]["name"],
    )
    return conversation, [opener]


def handle_message(conversation: Conversation, text: str, today: date | None = None) -> list[str]:
    """Act on one customer message and return the replies.

    Returns only after any TMS write has finished. Nothing is written to the
    TMS until the customer says yes to a read-back.
    """
    today = today or datetime.now(IST).date()
    with conversation.lock:
        if conversation.state == "closed":
            return [replies.ALREADY_BOOKED.format(**_proposal_words(conversation))]

        words = normalise(text)
        if conversation.state == "awaiting_confirmation":
            if words in YES_WORDS:
                return _book(conversation)
            if words in NO_WORDS:
                conversation.state = "open"
                return [replies.ASK_WHAT_TO_CHANGE]

        request = find_day_and_slot(words)
        if request is None:
            return [replies.ASK_DAY_AND_SLOT]

        days_ahead, slot = request
        conversation.proposed_date = today + timedelta(days=days_ahead)
        conversation.proposed_slot = slot
        conversation.state = "awaiting_confirmation"
        return [replies.READ_BACK.format(**_proposal_words(conversation))]


def _book(conversation: Conversation) -> list[str]:
    """Write the confirmed re-attempt to the TMS."""
    payload = {"date": conversation.proposed_date.isoformat(), "slot": conversation.proposed_slot}
    key = idempotency_key(conversation.ndr_id, "reattempt", payload)
    try:
        conversation.tms.schedule_reattempt(conversation.awb, payload["date"], payload["slot"], key)
    except TmsRejected:
        conversation.state = "open"
        return [replies.COULD_NOT_BOOK]
    except TmsUnavailable:
        # Still awaiting confirmation, so another "yes" tries again with the same key.
        return [replies.NOT_CONFIRMED_YET]

    conversation.state = "closed"
    # The caller's API key lives inside the client. Drop it once the work is done.
    conversation.tms.close()
    conversation.tms = None
    return [replies.BOOKED.format(**_proposal_words(conversation))]


def _proposal_words(conversation: Conversation) -> dict:
    day = conversation.proposed_date
    return {"day": f"{day:%A}, {day.day} {day:%b}", "slot": conversation.proposed_slot}


def normalise(text: str) -> str:
    """Lower case, punctuation removed, single spaces: "Yes, correct" -> "yes correct"."""
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def find_day_and_slot(words: str) -> tuple[int, str] | None:
    """Return (days from today, slot) if the message names exactly one of each."""
    days = []
    for phrase, days_ahead in DAY_WORDS.items():
        if phrase in words:
            days.append(days_ahead)
            words = words.replace(phrase, " ")
    slots = [slot for slot in SLOT_WORDS if slot in words]
    if len(days) == 1 and len(slots) == 1:
        return days[0], slots[0]
    return None


def idempotency_key(ndr_id: str, step: str, payload: dict) -> str:
    """The same NDR, step and payload always give the same key.

    The TMS returns its first answer when it sees a key again, so sending a
    write twice with this key cannot book twice.
    """
    text = json.dumps([ndr_id, step, payload], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()
