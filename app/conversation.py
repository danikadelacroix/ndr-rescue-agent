"""One conversation with one customer about one failed delivery.

A conversation is a row in the database. Each message loads the row, acts on
it and saves it again, so a restart in the middle of a chat loses nothing.

Each message goes through three stages:
    understand   what does the message mean, and which    app/reader.py
                 language is it in?                       app/language.py
    decide       which step does that call for, in the    app/policy.py
                 state this chat is in?
    act          take the step: reply, and write to the   this file
                 TMS if the customer has said yes

Every reply is fixed text from app/replies.py, in the language the customer
last wrote in.

A chat nobody is typing in is looked after by the timer: see "What the timer
does" further down. A person at the operations desk can take a chat over: see
"What the desk does".
"""

import json
import logging
import threading
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone

from app import clock, config, dates, db, events, extract, keys, language, outbox, pincodes, policy, reader, replies, tms
from app.understand import Understanding, understand

log = logging.getLogger(__name__)

# In characters, about what a chat app lets through. The time the word rules
# take grows fast with length, so a longer message is not read at all.
LONGEST_MESSAGE = 4000

# What is sent to the TMS as the reason for a return.
RETURN_REASONS = {
    "not_ordered": "Customer says they did not order this",
    "not_wanted": "Customer no longer wants the order",
}


@dataclass
class Conversation:
    id: str
    tenant: str
    ndr_id: str
    awb: str
    language: str = "en"  # the language replies are written in: one of language.LANGUAGES
    state: str = "open"  # one of policy.STATES
    # What was read back and waits for a yes: reattempt, address,
    # address_and_reattempt, prepaid or rto. Once the chat is closed, what was done.
    proposal: str | None = None
    # What the customer has asked for so far. It may still be incomplete: a
    # day without a slot, or an address whose pincode is wrong.
    proposed_date: date | None = None
    proposed_slot: str | None = None
    line1: str | None = None
    landmark: str | None = None
    pincode: str | None = None  # exactly as typed
    refusal: str | None = None  # why a return was asked for: a key of RETURN_REASONS
    flagged: str | None = None  # why the operations desk should look at this chat
    unclear_replies: int = 0
    # When the customer was told "we will confirm": they said yes, and the TMS
    # had not answered in time. Empty again once that is done or dropped.
    promised_at: str | None = None
    # Who at the operations desk has taken this chat over. While someone has,
    # the assistant does not answer in it. Only take_over and hand_back change this.
    taken_over_by: str | None = None
    # What is hidden before a model sees a message: the customer's names, and
    # every address the order or this chat has held. See app/mask.py.
    names: list[str] = field(default_factory=list)
    places: list[str] = field(default_factory=list)


class UnreadableOrder(Exception):
    """The TMS's record has no NDR id or no AWB, so nothing could be saved or written for it."""


# Messages for one conversation are handled one at a time, in order: one lock each.
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def start(ndr: dict, api_key: str) -> tuple[str, list[str]]:
    """Open a conversation for one failed delivery. Returns its id and the first message.

    If this NDR already has a conversation the customer has not answered yet,
    that one is returned and no second one is made. If the customer has opted
    out, nothing is sent at all.

    The order is someone else's data, so each part is read with tms.field,
    which gives None for anything missing. Only the two ids are needed.
    """
    ndr_id, awb = tms.field(ndr, "ndr_id"), tms.field(ndr, "awb")
    if not (ndr_id and awb):
        raise UnreadableOrder()
    tenant = tms.tenant_of(api_key)
    opens_in = language.for_ndr(ndr)
    reason_code = tms.field(ndr, "reason_code")
    name = tms.field(ndr, "customer", "name")
    opener = replies.opener(opens_in, reason_code, name, tms.field(ndr, "brand"), tms.field(ndr, "items", 0, "name"))
    names = json.dumps([name] if name else [])
    address = [tms.field(ndr, "address", part) for part in ("line1", "landmark", "city")]
    places = json.dumps([part for part in address if part])
    with db.transaction() as connection:
        earlier = connection.execute(
            "SELECT id, state,"
            "       EXISTS (SELECT 1 FROM events WHERE events.conversation_id = conversations.id"
            "               AND events.kind = 'message_in') AS answered"
            " FROM conversations WHERE tenant = ? AND ndr_id = ?",
            (tenant, ndr_id),
        ).fetchall()
        for row in earlier:
            if row["state"] == "opted_out":
                return row["id"], []

        keys.remember(connection, tenant, api_key)
        for row in earlier:
            if row["state"] == "open" and not row["answered"]:
                connection.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (db.now(), row["id"]))
                return row["id"], [opener]

        conversation_id = uuid.uuid4().hex
        connection.execute(
            "INSERT INTO conversations (id, tenant, ndr_id, awb, language, names, places, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (conversation_id, tenant, ndr_id, awb, opens_in, names, places, db.now(), db.now()),
        )
        started = {"awb": awb, "reason_code": reason_code, "language": opens_in}
        events.record(connection, tenant, ndr_id, "started", conversation_id, **started)
        events.record(connection, tenant, ndr_id, "reply_out", conversation_id, text=opener)
    return conversation_id, [opener]


def handle_message(conversation_id: str, text: str, now: datetime | None = None) -> list[str] | None:
    """Act on one customer message and return the replies. None means no such conversation.

    Returns only after any TMS write has finished, or when the request it is
    part of has run out of time (see app/budget.py). Nothing is written to the
    TMS until the customer says yes to a read-back, except an opt-out. `now`
    is when the message arrived: every date is worked out from it.

    If anything breaks once the message is on record, the customer still gets
    an answer: see _after_a_failure. An error before that is the caller's to
    handle, because nothing has happened yet and the message can be sent again.
    """
    if _load(conversation_id) is None:
        return None
    now = (now or clock.ist_now()).astimezone(clock.IST)
    too_long = len(text) > LONGEST_MESSAGE
    text = text[:LONGEST_MESSAGE]  # only the start of a message that is too long is kept
    with _lock_for(conversation_id):
        conversation = _load(conversation_id)
        # On record before anything is done with it.
        with db.transaction() as connection:
            _record(connection, conversation, "message_in", text=text, **({"cut": True} if too_long else {}))

        said = None
        try:
            if too_long:
                reading = reader.Reading(Understanding("unclear"), "rule")
            elif conversation.taken_over_by:
                # A person has this chat. The word rules alone read the message, to catch a STOP.
                reading = reader.Reading(understand(text), "rule")
            else:
                # The word rules read the message. If they are not sure, a model reads
                # it, masked. If the model cannot be used, the rules' read stands.
                reading = reader.read(text, conversation)
            said = reading.said
            if conversation.taken_over_by and said.intent != "opt_out":
                return _leave_it_to_the_desk(conversation)
            return _act_on(conversation, text, reading, now)
        except Exception as error:
            log.exception("a message could not be handled")
            asked_to_stop = said is not None and said.intent == "opt_out"
            return _after_a_failure(conversation_id, error, asked_to_stop)


def _act_on(conversation: Conversation, text: str, reading: reader.Reading, now: datetime) -> list[str]:
    """Decide the step for a message that has been read, take it, and save what changed."""
    said = reading.said
    flagged_before = conversation.flagged
    if reading.call and reading.call.outcome != "off":
        with db.transaction() as connection:
            call = {key: value for key, value in asdict(reading.call).items() if key != "answer"}
            _record(connection, conversation, "model_call", model=config.MODEL_NAME, **call)

    # Answer in the language of this message. STOP, a pincode or a bare
    # address shows no language, and the chat stays in the one it was in.
    conversation.language = language.of_text(text) or conversation.language
    step = policy.next_step(conversation.state, said.intent)
    promised = _promise(conversation)
    answers = STEPS[step](conversation, said, now)
    if promised and _promise(conversation) != promised:
        # "We will confirm" was said about one request. This message finished it or changed it.
        conversation.promised_at = None
    if reading.path == "degraded" and said.intent == "unclear":
        # Nobody could read it. The customer got the help reply, and the desk is told at once.
        conversation.flagged = "could not understand the customer, and the model was not available"

    with db.transaction() as connection:
        _save(connection, conversation)
        decided = {"intent": said.intent, "step": step, "state": conversation.state, "language": conversation.language}
        _record(connection, conversation, "decided", **decided, path=reading.path)
        if conversation.flagged != flagged_before:
            _record(connection, conversation, "flagged", reason=conversation.flagged)
        for answer in answers:
            _record(connection, conversation, "reply_out", text=answer)
        keys.forget_unneeded(connection)  # a chat that has just closed no longer needs its key
    return answers


def _leave_it_to_the_desk(conversation: Conversation) -> list[str]:
    """A person has this chat, so the assistant says nothing. The message is on record for them to answer."""
    with db.transaction() as connection:
        connection.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (db.now(), conversation.id))
    return []


def _after_a_failure(conversation_id: str, error: Exception, asked_to_stop: bool) -> list[str]:
    """Something broke while acting on a message. The customer still gets an answer, and the desk is told.

    The chat is taken as it was last saved, so whatever the failed step had
    half changed is dropped. If a write had already reached the TMS, the
    outbox has it on record, and the customer's next yes finds it there. The
    reply promises nothing. One promise is kept even now: a customer who said
    STOP is sent nothing more.
    """
    conversation = _load(conversation_id)
    if conversation.state == "opted_out":
        return []
    if asked_to_stop:
        conversation.state, conversation.flagged = "opted_out", "opt-out not sent to the TMS"
        reply = _say(conversation, "opted_out")
    else:
        conversation.flagged = "something went wrong while handling a message"
        reply = _say(conversation, "trouble")
    with db.transaction() as connection:
        # Only these two columns: this must work even if what broke was the full save.
        connection.execute(
            "UPDATE conversations SET state = ?, flagged = ?, updated_at = ? WHERE id = ?",
            (conversation.state, conversation.flagged, db.now(), conversation.id),
        )
        _record(connection, conversation, "flagged", reason=conversation.flagged, error=type(error).__name__)
        _record(connection, conversation, "reply_out", text=reply)
    return [reply]


# The steps. Each one changes the conversation, which handle_message then
# saves, and returns the replies to send. Their names are the cells of
# policy.TABLE.


def _collect(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    """Add what this message gave to what the chat already holds, then ask for what is missing or read it back."""
    if said.intent in ("pincode", "landmark") and conversation.line1 is None:
        # A pincode or a landmark on its own, with no address for it to belong to.
        return _take_step_for("unclear", conversation, said, now)

    if said.day_word:
        conversation.proposed_date = dates.wanted_date(said.day_word, now.date())
    if said.slot:
        conversation.proposed_slot = said.slot
    if said.address:  # a new address replaces the old one whole
        conversation.line1, conversation.landmark = said.address.line1, said.address.landmark
        conversation.pincode = said.address.pincode
    if said.pincode:
        conversation.pincode = said.pincode
    if said.landmark:
        conversation.landmark = said.landmark
    # Hidden from a model from now on, even after the customer says no to it.
    conversation.places += [part for part in (conversation.line1, conversation.landmark) if part and part not in conversation.places]
    return _ask_or_read_back(conversation, now)


def _ask_or_read_back(conversation: Conversation, now: datetime) -> list[str]:
    """Ask for the one thing still missing. If nothing is missing, read the request back."""
    conversation.proposal = None  # an offer of another kind, such as paying online, is replaced by this request
    if not (conversation.line1 or conversation.proposed_date or conversation.proposed_slot):
        # "Please deliver it again", with no day, no slot and no address.
        conversation.state = "open"
        return [_say(conversation, "ask_day_and_slot")]
    if conversation.line1 is not None:
        problem = _problem_with_pincode(conversation)
        if problem:
            conversation.state = "awaiting_pincode"
            return [problem]

    why_changed = None
    if conversation.proposed_date or conversation.proposed_slot:
        conversation.state = "open"
        if conversation.proposed_date is None:
            return [_say(conversation, "ask_day")]
        if conversation.proposed_slot is None:
            return [_say(conversation, "ask_slot")]
        # The date rule: if this day and slot cannot be booked, the nearest one that can is offered instead.
        offer = dates.propose(conversation.proposed_date, conversation.proposed_slot, now)
        conversation.proposed_date, conversation.proposed_slot, why_changed = offer.day, offer.slot, offer.why_changed
        conversation.proposal = "address_and_reattempt" if conversation.line1 else "reattempt"
    else:
        conversation.proposal = "address"
    return _read_back(conversation, why_changed)


def _problem_with_pincode(conversation: Conversation) -> str | None:
    """None if the courier delivers to the pincode held. Otherwise what to tell the customer."""
    pincode = conversation.pincode
    if pincode is None:
        return _say(conversation, "ask_pincode")
    if not extract.is_valid_pincode(pincode):
        return _say(conversation, "pincode_not_six_digits", pincode=pincode)
    with _tms_client(conversation) as client:
        if client is None:
            return _say(conversation, "timed_out")
        served = pincodes.is_served(client, pincode)
    if served is None:
        return _say(conversation, "pincode_not_checked")
    if not served:
        conversation.flagged = "pincode not served"
        return _say(conversation, "pincode_not_served", pincode=pincode)
    return None


def _read_back(conversation: Conversation, why_changed: str | None = None) -> list[str]:
    """Say what will be done and ask if it is correct. Nothing is done until the customer says yes."""
    conversation.state = "awaiting_confirmation"
    sentences = [*_what_is_proposed(conversation), _say(conversation, "is_this_correct")]
    if why_changed:  # sunday, too_far, slot_over or date_gone
        sentences.insert(0, _say(conversation, f"why_{why_changed}"))
    return [" ".join(sentences)]


def _what_is_proposed(conversation: Conversation) -> list[str]:
    sentences = [_say(conversation, f"read_back_{conversation.proposal}", **_words(conversation))]
    if conversation.proposal in ("address", "address_and_reattempt") and conversation.landmark is None:
        sentences.append(_say(conversation, "landmark_hint"))
    return sentences


def _confirm(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    """The customer said yes to the read-back. Check a date against the clock once more, then carry it out."""
    why_changed = _move_a_slot_that_has_passed(conversation, now)
    if why_changed:
        # Time has moved on since the read-back: the slot is over, or the day has gone.
        return _read_back(conversation, why_changed)
    return _carry_out(conversation)


def _move_a_slot_that_has_passed(conversation: Conversation, now: datetime) -> str | None:
    """If the day and slot proposed can no longer be booked, propose the nearest one that can. Returns why, or None.

    A delivery that is already saved in the outbox is left alone: the customer
    said yes to it in time, and the TMS has it or will get it.
    """
    if conversation.proposal not in ("reattempt", "address_and_reattempt"):
        return None
    reattempt = dict(_writes_for(conversation))["reattempt"]
    if outbox.status_of(conversation.tenant, conversation.ndr_id, "reattempt", reattempt):
        return None
    offer = dates.propose(conversation.proposed_date, conversation.proposed_slot, now)
    conversation.proposed_date, conversation.proposed_slot = offer.day, offer.slot
    return offer.why_changed


def _carry_out(conversation: Conversation) -> list[str]:
    """Save each write of the confirmed proposal in the outbox, which sends it to the TMS.

    A write the outbox already has a final answer for is not sent again and
    needs no TMS client. That is how the timer can finish a chat late.
    """
    with ExitStack() as opened:
        client = None
        for step, (action, payload) in enumerate(_writes_for(conversation), start=1):
            status = outbox.status_of(conversation.tenant, conversation.ndr_id, action, payload)
            if status in (None, "pending"):
                # Not saved yet, or saved with no clear answer yet: this one goes to the TMS now.
                client = client or opened.enter_context(_tms_client(conversation))
                if client is not None:
                    try:
                        status = outbox.submit(client, conversation.ndr_id, conversation.awb, action, payload, step)
                    except outbox.AlreadyResolved:
                        # This NDR already has a different outcome saved. Changing it is for a person to decide.
                        _forget_the_request(conversation)
                        conversation.flagged = "asked to change a saved outcome"
                        return [_say(conversation, "already_arranged")]
                elif status is None and conversation.promised_at:
                    # Promised after an earlier step went through, and now this one can never be sent.
                    return _after_giving_up(conversation, action)
                elif status is None:
                    # The chat sat untouched for so long that its key was deleted.
                    return [_say(conversation, "timed_out")]
            if status == "refused":
                return _after_a_refusal(conversation, action)
            if status == "gave_up":
                return _after_giving_up(conversation, action)
            if status != "done":
                # Saved, but the TMS has not confirmed it yet. The outbox keeps sending
                # it, and the timer tells the customer once there is an answer. Still
                # awaiting confirmation here, so another "yes" checks again too.
                conversation.promised_at = db.now()
                return [_say(conversation, "not_confirmed_yet")]

    conversation.state = "closed"
    return [_say(conversation, f"done_{conversation.proposal}", **_words(conversation))]


def _writes_for(conversation: Conversation) -> list[tuple[str, dict]]:
    """The TMS writes that carry out the proposal, in the order they must be made."""
    address = {"line1": conversation.line1, "pincode": conversation.pincode}
    if conversation.landmark:
        address["landmark"] = conversation.landmark
    reattempt = {
        "date": conversation.proposed_date.isoformat() if conversation.proposed_date else None,
        "slot": conversation.proposed_slot,
    }
    return {
        "reattempt": [("reattempt", reattempt)],
        "address": [("address", address)],
        "address_and_reattempt": [("address", address), ("reattempt", reattempt)],
        "prepaid": [("payment-mode", {"mode": "prepaid"})],
        "rto": [("rto", {"reason": RETURN_REASONS.get(conversation.refusal, RETURN_REASONS["not_wanted"])})],
    }[conversation.proposal]


def _after_a_refusal(conversation: Conversation, action: str) -> list[str]:
    """The TMS said no to a write. Say so, and leave it with the operations desk."""
    conversation.flagged = f"the TMS refused: {action}"
    conversation.state = "open"
    conversation.proposal = None
    if action == "reattempt":
        # Only the day and slot are dropped. An address that was written just before stays.
        conversation.proposed_date = conversation.proposed_slot = None
        return [_say(conversation, "could_not_book")]
    _forget_the_request(conversation)
    return [_say(conversation, "could_not_do")]


def _after_giving_up(conversation: Conversation, action: str) -> list[str]:
    """A write the customer said yes to will never be confirmed. Say so, and leave it with the operations desk.

    Either the outbox tried for two days and got no clear answer, or the key
    to send it with is gone. A step that was given up still holds this
    delivery's place in the outbox, so nothing else can be booked from this chat.
    """
    _forget_the_request(conversation)
    conversation.flagged = f"the TMS never confirmed: {action}"
    return [_say(conversation, "could_not_do")]


def _start_again(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    """The customer said no to the read-back."""
    was_an_address = conversation.line1 is not None
    _forget_the_request(conversation)
    return [_say(conversation, "ask_address_again" if was_an_address else "ask_what_to_change")]


def _ask_for_address(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    """The customer wants another address and has not sent one that can be read: ask for it in one message."""
    _forget_the_request(conversation)
    # A day and slot given in the same breath are kept, and read back together with the address.
    if said.day_word:
        conversation.proposed_date = dates.wanted_date(said.day_word, now.date())
    conversation.proposed_slot = said.slot
    if said.unreadable:
        conversation.flagged = "sent an address that could not be read"
    return [_say(conversation, "ask_address")]


def _offer_prepaid(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    _forget_the_request(conversation)
    conversation.proposal = "prepaid"
    return _read_back(conversation)


def _offer_return(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    """The customer did not order it or does not want it. No persuading: read the return back."""
    _forget_the_request(conversation)
    conversation.proposal, conversation.refusal = "rto", said.refusal
    return _read_back(conversation)


def _decline_demand(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    """A discount or money back is never promised. Whatever was pending is dropped, so a later yes books nothing."""
    _forget_the_request(conversation)
    return [_say(conversation, "no_price_change")]


def _close_politely(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    """An angry message: no argument, no write, a way to reach a person, and a flag for the desk."""
    _forget_the_request(conversation)
    conversation.flagged = "abuse"
    return [_say(conversation, "polite_close", contact=config.DESK_CONTACT)]


def _opt_out(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    """The customer said STOP. The one write that needs no yes. After it, nothing is ever sent again."""
    conversation.state = "opted_out"
    with _tms_client(conversation) as client:
        if client is None:
            conversation.flagged = "opt-out not sent to the TMS"
        elif outbox.submit(client, conversation.ndr_id, conversation.awb, "opt-out", {}, outbox.OPT_OUT_STEP) == "refused":
            conversation.flagged = "the TMS refused: opt-out"
    return [_say(conversation, "opted_out")]


def _stay_silent(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    return []


def _say_status(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    """The chat is closed. Say what was done and change nothing."""
    return [_say(conversation, f"status_{conversation.proposal}", **_words(conversation))]


def _ask_day_and_slot(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    """A bare yes with nothing to say yes to."""
    return [_say(conversation, "ask_day_and_slot")]


def _steer_back(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    """A message about something else: one line that brings it back to the delivery."""
    return [_say(conversation, "help")]


def _help(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    return _not_understood(conversation, _say(conversation, "help"))


def _ask_yes_or_no(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    """A read-back is waiting and the message was neither a yes nor a no: ask again."""
    question = " ".join([_say(conversation, "yes_or_no"), *_what_is_proposed(conversation), _say(conversation, "is_this_correct")])
    return _not_understood(conversation, question)


def _ask_for_pincode(conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    return _not_understood(conversation, _say(conversation, "ask_pincode"))


def _not_understood(conversation: Conversation, reply: str) -> list[str]:
    """Count a message that could not be understood. The second one flags the chat for the desk."""
    conversation.unclear_replies += 1
    if conversation.unclear_replies >= 2:
        conversation.flagged = "could not understand the customer"
    return [reply]


STEPS = {
    "collect": _collect,
    "confirm": _confirm,
    "start_again": _start_again,
    "ask_for_address": _ask_for_address,
    "offer_prepaid": _offer_prepaid,
    "offer_return": _offer_return,
    "decline_demand": _decline_demand,
    "close_politely": _close_politely,
    "opt_out": _opt_out,
    "stay_silent": _stay_silent,
    "say_status": _say_status,
    "ask_day_and_slot": _ask_day_and_slot,
    "steer_back": _steer_back,
    "help": _help,
    "ask_yes_or_no": _ask_yes_or_no,
    "ask_for_pincode": _ask_for_pincode,
}


def _take_step_for(intent: str, conversation: Conversation, said: Understanding, now: datetime) -> list[str]:
    return STEPS[policy.next_step(conversation.state, intent)](conversation, said, now)


# What the timer does, for the chats nobody is typing in. app/background.py
# calls follow_up every 30 seconds.
#
# None of this is the answer to a message, so none of it is ever returned by
# handle_message. It is added to the chat's history, which is where the chat
# page and the console read it.

NO_REPLY = "no reply after a reminder"
# The customer has been asked something, has not been told "we will confirm",
# no person has been asked to look yet, and no person has taken the chat over.
WAITING_FOR_THE_CUSTOMER = (
    "state IN ('open', 'awaiting_confirmation', 'awaiting_pincode')"
    " AND flagged IS NULL AND promised_at IS NULL AND taken_over_by IS NULL"
)
# Which chats are due what, as SQL. The times are compared as text: every one is UTC in the same format.
#
# The assistant answers every message in a chat it holds. So if the last thing
# on record for a chat is the customer's message, or the model call made to
# read it, the app was stopped while handling that message. A read-back was
# waiting for a yes, so the message may have been that yes: _answer_a_lost_yes
# checks whether it was.
DUE_AN_ANSWER_TO_A_LOST_YES = (
    "state = 'awaiting_confirmation' AND promised_at IS NULL AND taken_over_by IS NULL"
    " AND (SELECT kind FROM events WHERE conversation_id = conversations.id ORDER BY id DESC LIMIT 1)"
    " IN ('message_in', 'model_call')"
)
DUE_A_LATE_CONFIRMATION = "state = 'awaiting_confirmation' AND promised_at IS NOT NULL"
DUE_THE_REMINDER = f"{WAITING_FOR_THE_CUSTOMER} AND reminded_at IS NULL AND updated_at <= :remind_before"
DUE_A_FLAG = f"{WAITING_FOR_THE_CUSTOMER} AND reminded_at <= :flag_before AND updated_at <= :flag_before"


def follow_up(now: datetime | None = None) -> None:
    """One round of looking after the chats that are due something.

        an answer to a lost yes   the customer said yes, and the app was stopped before it answered
        a late confirmation       the customer said yes and was told "we will confirm"
        the reminder              no reply for REMINDER_AFTER_MINUTES. One per chat, ever
        a flag for the desk       still no reply FLAG_AFTER_REMINDER_MINUTES after the reminder

    `now` is what the chats' timestamps are compared with. Only tests pass it.
    """
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    times = {
        "remind_before": (now - timedelta(minutes=config.REMINDER_AFTER_MINUTES)).isoformat(),
        "flag_before": (now - timedelta(minutes=config.FLAG_AFTER_REMINDER_MINUTES)).isoformat(),
    }
    jobs = (
        (DUE_AN_ANSWER_TO_A_LOST_YES, _answer_a_lost_yes),  # first, so that customer is never reminded to say yes again
        (DUE_A_LATE_CONFIRMATION, _confirm_late),
        (DUE_THE_REMINDER, _remind),
        (DUE_A_FLAG, _flag_no_reply),
    )
    for due, job in jobs:
        for conversation_id in _chats(due, times):
            try:
                # One at a time with the chat's messages. A message may be in the middle
                # of being handled, so look again once it is this job's turn.
                with _lock_for(conversation_id):
                    if _chats(due, times, only=conversation_id):
                        job(_load(conversation_id))
            except Exception:
                # One chat that fails must not stop the others. The next round tries it again.
                log.exception("a chat could not be followed up")


def _chats(due: str, times: dict, only: str | None = None) -> list[str]:
    """The ids of the chats that are due this, longest untouched first. With `only`, that chat or nothing."""
    just_this_one = " AND id = :only" if only else ""
    with db.transaction() as connection:
        rows = connection.execute(
            f"SELECT id FROM conversations WHERE {due}{just_this_one} ORDER BY updated_at", {**times, "only": only}
        ).fetchall()
    return [row["id"] for row in rows]


def _remind(conversation: Conversation) -> None:
    """Send the one reminder this chat will ever get."""
    text = _reminder_for(conversation)
    with db.transaction() as connection:
        # Not through _save, which marks the chat as touched. A reminder is our
        # doing, and the customer has still not written.
        connection.execute(
            "UPDATE conversations SET reminded_at = ?, proposed_date = ?, proposed_slot = ? WHERE id = ?",
            (db.now(), _iso(conversation.proposed_date), conversation.proposed_slot, conversation.id),
        )
        _record(connection, conversation, "reminder", text=text)


def _reminder_for(conversation: Conversation) -> str:
    """What the reminder says: that we are waiting, the question this chat is waiting on, and the way to stop."""
    if conversation.state == "awaiting_confirmation":
        # The read-back again. If its slot has passed in the meantime, the nearest open one is offered.
        [question] = _read_back(conversation, _move_a_slot_that_has_passed(conversation, clock.ist_now()))
    elif conversation.state == "awaiting_pincode":
        question = _say(conversation, "ask_pincode")
    else:
        question = _say(conversation, "reminder_question")
    return " ".join([_say(conversation, "still_waiting"), question, replies.STOP_LINE[conversation.language]])


def _flag_no_reply(conversation: Conversation) -> None:
    """The reminder went unanswered. The chat stays open, and the operations desk is asked to look."""
    with db.transaction() as connection:
        connection.execute("UPDATE conversations SET flagged = ? WHERE id = ?", (NO_REPLY, conversation.id))
        _record(connection, conversation, "flagged", reason=NO_REPLY)


def _confirm_late(conversation: Conversation) -> None:
    """Finish what a customer was promised: do what their yes would do now, and say the result if there is one."""
    promised = _promise(conversation)
    saved = [outbox.status_of(conversation.tenant, conversation.ndr_id, action, payload) for action, payload in promised]
    if "pending" in saved:
        return  # the outbox is still sending it, and nothing here would make that faster
    flagged_before = conversation.flagged
    answers = _confirm(conversation, Understanding("yes"), clock.ist_now())
    if _promise(conversation) == promised:
        return  # a second write went out and has no answer yet: still nothing new to say
    conversation.promised_at = None
    _save_what_the_timer_did(conversation, answers, flagged_before)


def _answer_a_lost_yes(conversation: Conversation) -> None:
    """The app was stopped while handling a message in this chat. If it was a yes, carry on from it.

    A write is saved in the outbox only after a customer's yes to exactly that
    read-back. So if the first write of this chat's read-back is there, the
    message that was cut off was that yes. (Or another chat about the same
    delivery got the same yes earlier. Then the booking is made all the same,
    and saying so is true.) The customer is not asked again.
    """
    action, payload = _writes_for(conversation)[0]
    status = outbox.status_of(conversation.tenant, conversation.ndr_id, action, payload)
    if status is None:
        return  # no write for this read-back was saved, so nothing says the message was a yes
    flagged_before = conversation.flagged
    if status == "pending":
        # The outbox is still sending it, and has just tried in this round. Say what the yes would have been told.
        conversation.promised_at = db.now()
        answers = [_say(conversation, "not_confirmed_yet")]
    else:
        answers = _confirm(conversation, Understanding("yes"), clock.ist_now())
    _save_what_the_timer_did(conversation, answers, flagged_before)


def _save_what_the_timer_did(conversation: Conversation, answers: list[str], flagged_before: str | None) -> None:
    """Save a chat the timer has moved on. What it tells the customer goes into the history, marked as late."""
    with db.transaction() as connection:
        _save(connection, conversation)
        if conversation.flagged != flagged_before:
            _record(connection, conversation, "flagged", reason=conversation.flagged)
        for answer in answers:
            _record(connection, conversation, "reply_out", text=answer, late=True)
        keys.forget_unneeded(connection)  # a chat that has just closed no longer needs its key


def _promise(conversation: Conversation) -> list[tuple[str, dict]] | None:
    """The writes the customer was told we would confirm. None if nothing is promised."""
    if conversation.promised_at and conversation.proposal and conversation.state == "awaiting_confirmation":
        return _writes_for(conversation)
    return None


# What the desk does. A person at the operations desk can take a chat over
# with a button in the console (app/console.py). From then on the assistant is
# silent in that chat: it answers no message and sends no reminder. Two things
# still happen, because the customer is owed them whoever has the chat: a STOP
# is obeyed, and a booking they had already said yes to is finished and
# confirmed. Each function returns None if this TMS account has no such chat.


def take_over(conversation_id: str, tenant: str, by: str) -> str | None:
    """A person takes this chat. Returns "done", or "opted_out" for a customer nobody may write to."""
    with _chat_of(tenant, conversation_id) as conversation:
        if conversation is None:
            return None
        if conversation.state == "opted_out":
            return "opted_out"
        if conversation.taken_over_by is None:
            with db.transaction() as connection:
                connection.execute("UPDATE conversations SET taken_over_by = ? WHERE id = ?", (by, conversation.id))
                _record(connection, conversation, "taken_over", by=by)
        return "done"


def hand_back(conversation_id: str, tenant: str, by: str) -> str | None:
    """The person gives the chat back, and the assistant answers the next message. Returns "done"."""
    with _chat_of(tenant, conversation_id) as conversation:
        if conversation is None:
            return None
        if conversation.taken_over_by is None:
            return "done"  # nobody had taken it
        if conversation.state not in ("closed", "opted_out") and not conversation.promised_at:
            # What was asked for before the person stepped in is dropped. The customer
            # and the person may have agreed something else, so a later yes must not book it.
            _forget_the_request(conversation)
        with db.transaction() as connection:
            _save(connection, conversation)  # this also starts the customer's wait for a reminder again
            connection.execute("UPDATE conversations SET taken_over_by = NULL WHERE id = ?", (conversation.id,))
            _record(connection, conversation, "handed_back", by=by)
        return "done"


def desk_reply(conversation_id: str, tenant: str, by: str, text: str) -> str | None:
    """The person who has the chat writes to the customer. Returns "sent", or why it was not sent."""
    text = text.strip()
    with _chat_of(tenant, conversation_id) as conversation:
        if conversation is None:
            return None
        if conversation.state == "opted_out":
            return "opted_out"  # the customer said STOP: nobody writes to them again
        if conversation.taken_over_by is None:
            return "not_taken_over"  # the assistant has this chat: take it over first
        if not text:
            return "empty"
        if len(text) > LONGEST_MESSAGE:
            return "too_long"
        with db.transaction() as connection:
            connection.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (db.now(), conversation.id))
            _record(connection, conversation, "desk_reply", text=text, by=by)
        return "sent"


@contextmanager
def _chat_of(tenant: str, conversation_id: str):
    """One chat of this TMS account, held so that no message and no timer job changes it meanwhile. None if there is none."""
    found = _load(conversation_id)
    if found is None or found.tenant != tenant:
        yield None
        return
    with _lock_for(conversation_id):
        yield _load(conversation_id)


# Helpers


def _forget_the_request(conversation: Conversation) -> None:
    """Drop everything asked for so far. Nothing is waiting for a yes any more."""
    conversation.state = "open"
    conversation.proposal = conversation.refusal = None
    conversation.proposed_date = conversation.proposed_slot = None
    conversation.line1 = conversation.landmark = conversation.pincode = None


def _say(conversation: Conversation, situation: str, **blanks) -> str:
    """The reply for a situation, in the language this chat is in."""
    return replies.say(conversation.language, situation, **blanks)


def _words(conversation: Conversation) -> dict:
    """The blanks a reply may need, filled in from the conversation, in the chat's language."""
    words = {}
    if conversation.proposed_date:
        words["day"] = replies.day_in_words(conversation.language, conversation.proposed_date)
    if conversation.proposed_slot:
        words["slot"] = replies.slot_in_words(conversation.language, conversation.proposed_slot)
    if conversation.line1:
        layout = "address_with_landmark" if conversation.landmark else "address_without_landmark"
        parts = {"line1": conversation.line1, "landmark": conversation.landmark, "pincode": conversation.pincode}
        words["address"] = _say(conversation, layout, **parts)
    return words


@contextmanager
def _tms_client(conversation: Conversation):
    """A TMS client for this conversation's account, closed afterwards. None if its key is no longer stored."""
    api_key = keys.get(conversation.tenant)
    if api_key is None:
        yield None
        return
    client = tms.client_for(api_key)
    try:
        yield client
    finally:
        client.close()


def _load(conversation_id: str) -> Conversation | None:
    with db.transaction() as connection:
        row = connection.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    if row is None:
        return None
    return Conversation(
        id=row["id"],
        tenant=row["tenant"],
        ndr_id=row["ndr_id"],
        awb=row["awb"],
        language=row["language"],
        state=row["state"],
        proposal=row["proposal"],
        proposed_date=date.fromisoformat(row["proposed_date"]) if row["proposed_date"] else None,
        proposed_slot=row["proposed_slot"],
        line1=row["line1"],
        landmark=row["landmark"],
        pincode=row["pincode"],
        refusal=row["refusal"],
        flagged=row["flagged"],
        unclear_replies=row["unclear_replies"],
        promised_at=row["promised_at"],
        taken_over_by=row["taken_over_by"],
        names=json.loads(row["names"]),
        places=json.loads(row["places"]),
    )


def _save(connection, conversation: Conversation) -> None:
    connection.execute(
        "UPDATE conversations SET language = ?, state = ?, proposal = ?, proposed_date = ?, proposed_slot = ?,"
        " line1 = ?, landmark = ?, pincode = ?, refusal = ?, flagged = ?, unclear_replies = ?, promised_at = ?,"
        " places = ?, updated_at = ?"
        " WHERE id = ?",
        (
            conversation.language,
            conversation.state,
            conversation.proposal,
            _iso(conversation.proposed_date),
            conversation.proposed_slot,
            conversation.line1,
            conversation.landmark,
            conversation.pincode,
            conversation.refusal,
            conversation.flagged,
            conversation.unclear_replies,
            conversation.promised_at,
            json.dumps(conversation.places),
            db.now(),
            conversation.id,
        ),
    )


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day else None


def _record(connection, conversation: Conversation, kind: str, **detail) -> None:
    events.record(connection, conversation.tenant, conversation.ndr_id, kind, conversation.id, **detail)


def _lock_for(conversation_id: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(conversation_id, threading.Lock())
