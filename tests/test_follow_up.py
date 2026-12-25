"""What the timer does when nobody is typing.

    the reminder    a customer who has not replied gets one, after a wait that is a setting
    the flag        still no reply after it: the chat is flagged for the operations desk
    the late word   a customer who was told "we will confirm" is told once the TMS has answered

None of the three is the answer to a message, so none is ever returned by the
eval endpoints. They go into the chat's history, where the chat page and the
console read them.

The timer's work is run by hand here, and told what time to believe.
"""

import json
import runpy
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import background, config, conversation, db, events, outbox, replies, tms
from app.conversation import handle_message
from app.language import LANGUAGES, of_text
from app.main import app
from app.tms import MAX_ATTEMPTS, tenant_of
from tests.fake_model import answer
from tests.fake_tms import GOOD_KEY
from tests.threads import at_the_same_moment
from tests.times import NEXT_MON, THU, WED, at

TENANT = tenant_of(GOOD_KEY)
NO_REPLY = "no reply after a reminder"
AN_ADDRESS = "Flat 5, Sunrise Towers, near Petrol Pump, pincode 400021"


class Wall:
    """The time the database stamps on its rows, moved by hand. It starts at the real time and only goes forward."""

    def __init__(self):
        self.now = datetime.now(timezone.utc)

    def forward(self, minutes: float = 0, hours: float = 0) -> None:
        self.now += timedelta(minutes=minutes, hours=hours)


@pytest.fixture(autouse=True)
def wall(monkeypatch):
    pretend = Wall()
    monkeypatch.setattr(db, "now", lambda: pretend.now.isoformat())
    return pretend


@pytest.fixture
def run(wall):
    """One round of the timer's work, at the time on the wall."""
    return lambda: background.run_once(now=wall.now)


@pytest.fixture
def later(wall, run):
    """Let that many minutes pass, then run the timer's work once."""

    def later(minutes: float = 0, hours: float = 0):
        wall.forward(minutes, hours)
        run()

    return later


@pytest.fixture
def chat(fake_tms):
    """A new conversation about the failed delivery AWB1. The customer has said nothing yet."""
    conversation_id, _ = conversation.start(fake_tms.ndrs["AWB1"], GOOD_KEY)
    return conversation_id


def chat_in(fake_tms, language, awb="AWB-L"):
    conversation_id, messages = conversation.start(fake_tms.add_ndr(awb, language=language), GOOD_KEY)
    return conversation_id, messages[0]


def say(chat, text):
    return handle_message(chat, text)[0]


def row(chat):
    with db.transaction() as connection:
        return connection.execute("SELECT * FROM conversations WHERE id = ?", (chat,)).fetchone()


def history(chat):
    """Every event of one conversation, oldest first."""
    with db.transaction() as connection:
        rows = connection.execute("SELECT kind, detail FROM events WHERE conversation_id = ? ORDER BY id", (chat,)).fetchall()
    return [{"kind": row["kind"], "detail": json.loads(row["detail"])} for row in rows]


def kinds(chat):
    return [event["kind"] for event in history(chat)]


def reminders(chat):
    return [event["detail"]["text"] for event in history(chat) if event["kind"] == "reminder"]


def flags(chat):
    return [event["detail"]["reason"] for event in history(chat) if event["kind"] == "flagged"]


def late_words(chat):
    return [event["detail"]["text"] for event in history(chat) if event["kind"] == "reply_out" and event["detail"].get("late")]


def written(fake_tms, awb="AWB1"):
    """The events our writes have added to the shipment's timeline, in order."""
    return [entry["event"] for entry in fake_tms.shipments[awb]["timeline"][1:]]


def english(situation, **blanks):
    return replies.say("en", situation, **blanks)


def stored_keys():
    with db.transaction() as connection:
        return [row["api_key"] for row in connection.execute("SELECT api_key FROM tms_keys")]


def forget_every_key():
    with db.transaction() as connection:
        connection.execute("DELETE FROM tms_keys")


def settings_with(monkeypatch, **environment):
    """The settings as app/config.py would read them from this environment. The app's own settings are not touched."""
    for name in ("REMINDER_AFTER_MINUTES", "FLAG_AFTER_REMINDER_MINUTES"):
        monkeypatch.delenv(name, raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    return runpy.run_path(config.__file__)


# The reminder


def test_a_customer_who_does_not_reply_gets_a_reminder_once_the_wait_is_over(chat, later):
    later(minutes=31)

    assert len(reminders(chat)) == 1
    assert kinds(chat) == ["started", "reply_out", "reminder"]


def test_there_is_no_reminder_while_the_wait_is_still_running(chat, later):
    later(minutes=29)

    assert reminders(chat) == []


def test_the_wait_is_30_minutes_unless_the_setting_says_otherwise(monkeypatch):
    assert settings_with(monkeypatch)["REMINDER_AFTER_MINUTES"] == 30
    assert settings_with(monkeypatch, REMINDER_AFTER_MINUTES="3")["REMINDER_AFTER_MINUTES"] == 3
    assert settings_with(monkeypatch, REMINDER_AFTER_MINUTES="0.5")["REMINDER_AFTER_MINUTES"] == 0.5


def test_the_wait_is_a_setting(chat, later, monkeypatch):
    monkeypatch.setattr(config, "REMINDER_AFTER_MINUTES", 3)

    later(minutes=2)
    assert reminders(chat) == []

    later(minutes=2)
    assert len(reminders(chat)) == 1


def test_a_chat_gets_one_reminder_and_never_a_second(chat, later, monkeypatch):
    monkeypatch.setattr(config, "FLAG_AFTER_REMINDER_MINUTES", 10_000)  # so that the flag does not end the story first
    for _ in range(5):
        later(minutes=31)

    assert len(reminders(chat)) == 1


def test_two_rounds_of_the_timer_at_the_same_moment_send_one_reminder(chat, wall):
    wall.forward(minutes=31)

    at_the_same_moment([lambda: background.run_once(now=wall.now)] * 4)

    assert len(reminders(chat)) == 1


def test_the_wait_starts_again_each_time_the_customer_writes(chat, wall, later):
    wall.forward(minutes=20)
    say(chat, "tomorrow")  # the assistant asks which time of day

    later(minutes=25)  # 45 minutes after the opener, 25 after the customer last wrote
    assert reminders(chat) == []

    later(minutes=10)
    assert len(reminders(chat)) == 1


def test_the_timer_may_be_told_the_time_in_indian_time(chat, wall):
    wall.forward(minutes=29)
    background.run_once(now=wall.now.astimezone(at(WED, 10).tzinfo))
    assert reminders(chat) == []

    wall.forward(minutes=2)
    background.run_once(now=wall.now.astimezone(at(WED, 10).tzinfo))
    assert len(reminders(chat)) == 1


def test_a_reminder_is_part_of_the_history_of_the_failed_delivery(chat, later):
    later(minutes=31)

    last = events.timeline(TENANT, "NDR-AWB1")[-1]

    assert (last["kind"], last["conversation_id"]) == ("reminder", chat)
    assert last["detail"] == {"text": reminders(chat)[0]}


def test_a_reminder_writes_nothing_to_the_tms_and_does_not_even_call_it(chat, fake_tms, later):
    calls_before = list(fake_tms.calls)

    later(minutes=31)

    assert fake_tms.calls == calls_before
    assert fake_tms.write_keys == []


def test_a_reminder_does_not_count_as_someone_touching_the_chat(chat, later):
    touched = row(chat)["updated_at"]

    later(minutes=31)

    assert row(chat)["updated_at"] == touched  # the 48 hours after which a chat stops counting still run from here


def test_a_message_after_the_reminder_is_handled_as_usual(chat, fake_tms, later):
    later(minutes=31)

    assert "Thursday, 24 Dec in the evening" in say(chat, "tomorrow evening")
    assert "booked" in say(chat, "yes")
    assert written(fake_tms) == ["REATTEMPT_SCHEDULED"]


# What the reminder says


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_reminder_to_a_customer_who_never_answered_asks_again_and_ends_with_the_way_to_stop(fake_tms, later, language):
    chat, opener = chat_in(fake_tms, language)

    later(minutes=31)

    [reminder] = reminders(chat)
    parts = [replies.say(language, "still_waiting"), replies.say(language, "reminder_question"), replies.STOP_LINE[language]]
    assert reminder == " ".join(parts)
    assert of_text(reminder) == language
    assert len(reminder) < len(opener)


def test_the_reminder_is_in_the_language_the_customer_last_wrote_in(chat, later):
    say(chat, "kal aa jao")  # the order says English, the customer writes Hinglish

    later(minutes=31)

    assert reminders(chat)[0].startswith(replies.say("hinglish", "still_waiting"))
    assert reminders(chat)[0].endswith(replies.STOP_LINE["hinglish"])


def test_the_reminder_repeats_a_read_back_that_is_waiting_for_a_yes(chat, later):
    read_back = say(chat, "tomorrow evening")

    later(minutes=31)

    assert reminders(chat) == [f"{english('still_waiting')} {read_back} {replies.STOP_LINE['en']}"]


def test_the_reminder_does_not_repeat_a_slot_that_has_passed(chat, fake_tms, fake_clock, later):
    say(chat, "today morning")
    fake_clock.ist = at(WED, 13)  # the morning is over

    later(minutes=31)

    afternoon = english("read_back_reattempt", day=replies.day_in_words("en", WED), slot=replies.slot_in_words("en", "afternoon"))
    question = f"{english('why_slot_over')} {afternoon} {english('is_this_correct')}"
    assert reminders(chat) == [f"{english('still_waiting')} {question} {replies.STOP_LINE['en']}"]
    assert row(chat)["proposed_slot"] == "afternoon"

    assert "booked" in handle_message(chat, "yes", at(WED, 13))[0]
    assert fake_tms.shipments["AWB1"]["next_attempt"] == {"date": WED.isoformat(), "slot": "afternoon"}


def test_the_reminder_asks_for_a_pincode_that_is_still_missing(chat, later):
    assert say(chat, "Flat 5, Sunrise Towers, near Petrol Pump") == english("ask_pincode")

    later(minutes=31)

    assert reminders(chat) == [f"{english('still_waiting')} {english('ask_pincode')} {replies.STOP_LINE['en']}"]


def test_a_reminder_promises_nothing(fake_tms, later):
    for language in LANGUAGES:
        chat, _ = chat_in(fake_tms, language, awb=f"AWB-{language}")
        say(chat, AN_ADDRESS)
    later(minutes=31)

    for language in LANGUAGES:
        [reminder] = reminders(row_id(f"NDR-AWB-{language}"))
        assert not any(word in reminder.lower() for word in ("booked", "done", "refund", "discount", "http"))


def row_id(ndr_id):
    with db.transaction() as connection:
        return connection.execute("SELECT id FROM conversations WHERE ndr_id = ?", (ndr_id,)).fetchone()["id"]


# The reminder and the eval endpoints

web = TestClient(app)


def test_a_reminder_is_never_returned_inside_an_eval_response(fake_tms, later):
    chat = web.post("/api/eval/conversations", json={"awb": "AWB1", "tms_api_key": GOOD_KEY}).json()["conversation_id"]
    later(minutes=31)
    [reminder] = reminders(chat)

    answer = web.post(f"/api/eval/conversations/{chat}/messages", json={"text": "tomorrow evening"})

    messages = [message["text"] for message in answer.json()["messages"]]
    assert messages == [english("read_back_reattempt", day="Thursday, 24 Dec", slot="evening") + " " + english("is_this_correct")]
    assert reminder not in " ".join(messages)


def test_a_second_start_after_the_reminder_returns_the_opener_and_nothing_else(fake_tms, later):
    first = web.post("/api/eval/conversations", json={"awb": "AWB1", "tms_api_key": GOOD_KEY}).json()
    later(minutes=31)

    again = web.post("/api/eval/conversations", json={"awb": "AWB1", "tms_api_key": GOOD_KEY}).json()

    assert again == first


# Who is not reminded


def booked(chat, fake_tms, monkeypatch):
    say(chat, "tomorrow evening")
    say(chat, "yes")


def opted_out(chat, fake_tms, monkeypatch):
    say(chat, "STOP")


def angry(chat, fake_tms, monkeypatch):
    say(chat, "You are all useless")  # closed politely, with a flag for the desk


def not_understood_twice(chat, fake_tms, monkeypatch):
    say(chat, "Who won the election?")
    say(chat, "hello there")


def told_that_something_went_wrong(chat, fake_tms, monkeypatch):
    def broken_step(*anything):
        raise RuntimeError("a bug in a step")

    monkeypatch.setitem(conversation.STEPS, "collect", broken_step)
    assert say(chat, "tomorrow evening") == english("trouble")


def waiting_for_the_tms(chat, fake_tms, monkeypatch):
    say(chat, "tomorrow evening")
    fake_tms.lose_next_write_responses = 10_000  # the TMS never gives a clear answer
    assert say(chat, "yes") == english("not_confirmed_yet")


@pytest.mark.parametrize(
    "what_happened", [booked, opted_out, angry, not_understood_twice, told_that_something_went_wrong, waiting_for_the_tms]
)
def test_a_chat_that_is_not_waiting_for_the_customer_gets_no_reminder_and_no_flag(chat, fake_tms, later, monkeypatch, what_happened):
    what_happened(chat, fake_tms, monkeypatch)
    flags_before = flags(chat)

    later(minutes=31)
    later(minutes=31)
    later(hours=5)

    assert reminders(chat) == []
    assert flags(chat) == flags_before
    assert NO_REPLY not in flags(chat)


def test_a_customer_who_said_stop_after_the_reminder_hears_nothing_more_and_is_not_flagged(chat, later):
    later(minutes=31)
    say(chat, "STOP")
    said_so_far = kinds(chat)

    later(minutes=31)
    later(hours=5)

    assert kinds(chat) == said_so_far
    assert row(chat)["flagged"] is None


def test_a_message_that_is_being_handled_holds_the_reminder_back(chat, fake_tms, wall):
    other, _ = conversation.start(fake_tms.add_ndr("AWB2"), GOOD_KEY)  # nobody is writing in this one
    wall.forward(minutes=31)
    lock = conversation._lock_for(chat)
    lock.acquire()  # as a message being handled does
    timer = threading.Thread(target=background.run_once, kwargs={"now": wall.now})
    timer.start()
    time.sleep(0.3)  # the timer has found the chat and is waiting for its turn
    with db.transaction() as connection:  # the message is answered: the chat has just been touched
        connection.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (wall.now.isoformat(), chat))
    lock.release()
    timer.join()

    assert reminders(chat) == []
    assert len(reminders(other)) == 1


def test_one_chat_that_cannot_be_followed_up_does_not_stop_the_others(chat, fake_tms, wall, later, monkeypatch, production_logs):
    wall.forward(minutes=1)
    other, _ = conversation.start(fake_tms.add_ndr("AWB2", name="Ravi Kumar"), GOOD_KEY)
    real = conversation._reminder_for

    def breaks_for_the_first(chat_to_remind):
        if chat_to_remind.id == chat:
            raise RuntimeError("could not write to Ravi Kumar on 98765 43210")
        return real(chat_to_remind)

    monkeypatch.setattr(conversation, "_reminder_for", breaks_for_the_first)
    later(minutes=31)

    assert (len(reminders(chat)), len(reminders(other))) == (0, 1)
    logged = production_logs.getvalue()
    assert "a chat could not be followed up" in logged
    assert "98765" not in logged

    monkeypatch.setattr(conversation, "_reminder_for", real)
    later()
    assert len(reminders(chat)) == 1


# The flag for the desk


def test_a_customer_still_silent_after_the_reminder_is_flagged_for_the_desk(chat, later):
    touched = row(chat)["updated_at"]
    later(minutes=31)
    later(minutes=31)

    assert row(chat)["flagged"] == NO_REPLY
    assert row(chat)["updated_at"] == touched  # a flag is our doing too
    assert kinds(chat) == ["started", "reply_out", "reminder", "flagged"]
    assert history(chat)[-1]["detail"] == {"reason": NO_REPLY}


def test_there_is_no_flag_while_the_second_wait_is_still_running(chat, later):
    later(minutes=31)
    later(minutes=29)

    assert row(chat)["flagged"] is None


def test_the_second_wait_is_the_same_as_the_first_unless_its_own_setting_says_otherwise(monkeypatch):
    assert settings_with(monkeypatch)["FLAG_AFTER_REMINDER_MINUTES"] == 30
    assert settings_with(monkeypatch, REMINDER_AFTER_MINUTES="3")["FLAG_AFTER_REMINDER_MINUTES"] == 3
    assert settings_with(monkeypatch, REMINDER_AFTER_MINUTES="3", FLAG_AFTER_REMINDER_MINUTES="")["FLAG_AFTER_REMINDER_MINUTES"] == 3
    both = settings_with(monkeypatch, REMINDER_AFTER_MINUTES="3", FLAG_AFTER_REMINDER_MINUTES="10")
    assert (both["REMINDER_AFTER_MINUTES"], both["FLAG_AFTER_REMINDER_MINUTES"]) == (3, 10)


def test_the_second_wait_is_a_setting_of_its_own(chat, later, monkeypatch):
    monkeypatch.setattr(config, "FLAG_AFTER_REMINDER_MINUTES", 5)
    later(minutes=31)

    later(minutes=4)
    assert row(chat)["flagged"] is None

    later(minutes=2)
    assert row(chat)["flagged"] == NO_REPLY


def test_the_flag_leaves_the_time_of_the_reminder_on_record(chat, later):
    later(minutes=31)
    reminded = row(chat)["reminded_at"]
    later(minutes=31)

    # The reminder stays the one this chat will ever get, whatever the desk later does with the flag.
    assert row(chat)["flagged"] == NO_REPLY
    assert reminded is not None and row(chat)["reminded_at"] == reminded


def test_the_chat_is_flagged_once(chat, later):
    for _ in range(5):
        later(minutes=31)

    assert flags(chat) == [NO_REPLY]
    assert len(reminders(chat)) == 1


def test_only_the_chat_that_went_unanswered_is_flagged(chat, fake_tms, wall, later):
    later(minutes=31)  # the first chat gets its reminder
    wall.forward(minutes=20)
    other, _ = conversation.start(fake_tms.add_ndr("AWB2"), GOOD_KEY)  # a chat that has only just opened

    later(minutes=11)

    assert row(chat)["flagged"] == NO_REPLY
    assert row(other)["flagged"] is None
    assert reminders(other) == []


def test_a_customer_is_given_the_second_wait_however_late_the_reminder_went(chat, later):
    later(hours=3)  # the app was down, say: the reminder goes late

    assert len(reminders(chat)) == 1
    assert row(chat)["flagged"] is None

    later(minutes=31)
    assert row(chat)["flagged"] == NO_REPLY


def test_a_customer_who_answers_the_reminder_and_goes_quiet_again_is_flagged_and_not_reminded_twice(chat, wall, later):
    later(minutes=31)
    wall.forward(minutes=10)
    say(chat, "tomorrow")  # the assistant asks which time of day

    later(minutes=29)
    assert row(chat)["flagged"] is None

    later(minutes=2)
    assert row(chat)["flagged"] == NO_REPLY
    assert len(reminders(chat)) == 1


def test_a_flagged_chat_stays_open_and_a_later_message_is_handled_as_usual(chat, fake_tms, later):
    later(minutes=31)
    later(minutes=31)

    assert row(chat)["state"] == "open"
    assert "Thursday, 24 Dec in the evening" in say(chat, "tomorrow evening")
    assert "booked" in say(chat, "yes")
    assert written(fake_tms) == ["REATTEMPT_SCHEDULED"]
    assert row(chat)["flagged"] == NO_REPLY  # the desk can still see why it was asked to look


def test_no_reply_does_not_replace_a_reason_the_desk_already_has(chat, later, fake_model):
    later(minutes=31)
    say(chat, "Who won the election?")
    say(chat, "hello there")
    reason = row(chat)["flagged"]
    assert reason is not None

    later(minutes=31)
    later(hours=5)

    assert row(chat)["flagged"] == reason
    assert NO_REPLY not in flags(chat)


def test_nothing_is_written_to_the_tms_for_a_customer_who_never_replies(chat, fake_tms, later):
    later(minutes=31)
    later(minutes=31)
    later(hours=50)

    assert fake_tms.write_keys == []
    assert written(fake_tms) == []


# A confirmation that comes late
#
# The customer said yes, the TMS gave no clear answer inside the time the
# request had, and the reply was "we have received your request and will
# confirm it shortly". The outbox keeps sending. This is the confirming.


@pytest.fixture
def promised(chat, fake_tms):
    """A chat whose customer has said yes to "tomorrow evening" and was told "we will confirm"."""
    say(chat, "tomorrow evening")
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS  # the write happens, and every answer to it is lost
    assert say(chat, "yes") == english("not_confirmed_yet")
    return chat


def test_a_booking_the_tms_confirms_late_closes_the_chat_and_tells_the_customer(promised, fake_tms, run):
    run()

    done = english("done_reattempt", day="Thursday, 24 Dec", slot="evening")
    assert (row(promised)["state"], row(promised)["promised_at"]) == ("closed", None)
    assert history(promised)[-1] == {"kind": "reply_out", "detail": {"text": done, "late": True}}
    assert written(fake_tms) == ["REATTEMPT_SCHEDULED"]


def test_the_late_confirmation_is_said_once(promised, later):
    for _ in range(4):
        later(minutes=1)

    assert len(late_words(promised)) == 1


def test_after_the_late_confirmation_a_message_gets_the_status_line(promised, fake_tms, run):
    run()

    assert say(promised, "yes") == english("status_reattempt", day="Thursday, 24 Dec", slot="evening")
    assert written(fake_tms) == ["REATTEMPT_SCHEDULED"]


def test_nothing_more_is_said_while_the_tms_has_still_not_answered(promised, fake_tms, later):
    fake_tms.lose_next_write_responses = 10_000
    said_so_far = [event for event in history(promised) if event["kind"] in ("reply_out", "reminder")]

    later(minutes=1)
    later(minutes=45)

    assert [event for event in history(promised) if event["kind"] in ("reply_out", "reminder")] == said_so_far
    assert row(promised)["state"] == "awaiting_confirmation"
    assert row(promised)["flagged"] is None


def test_a_write_with_no_answer_yet_is_tried_once_a_round_and_not_twice(promised, fake_tms, run):
    fake_tms.lose_next_write_responses = 10_000
    calls_before = len(fake_tms.calls)

    run()

    assert len(fake_tms.calls) - calls_before == MAX_ATTEMPTS  # the outbox's tries, and none from the late confirmation


def test_the_late_confirmation_is_never_returned_inside_an_eval_response(promised, run):
    run()
    [late] = late_words(promised)

    answer = web.post(f"/api/eval/conversations/{promised}/messages", json={"text": "thanks"})

    assert late not in [message["text"] for message in answer.json()["messages"]]


def test_a_yes_that_gets_there_before_the_timer_closes_the_chat_and_the_timer_adds_nothing(promised, fake_tms):
    outbox.send_pending(tms.client_for)  # the outbox gets its answer

    assert "booked" in say(promised, "yes")
    assert row(promised)["promised_at"] is None
    conversation.follow_up()

    assert late_words(promised) == []
    assert written(fake_tms) == ["REATTEMPT_SCHEDULED"]


def test_a_yes_that_is_being_handled_holds_the_late_confirmation_back(promised, production_logs):
    outbox.send_pending(tms.client_for)  # the outbox has its answer
    lock = conversation._lock_for(promised)
    lock.acquire()  # as the customer's own yes does
    timer = threading.Thread(target=conversation.follow_up)
    timer.start()
    time.sleep(0.3)  # the timer has found the chat and is waiting for its turn
    with db.transaction() as connection:  # the yes is answered, and the chat is closed
        connection.execute("UPDATE conversations SET state = 'closed', promised_at = NULL WHERE id = ?", (promised,))
    lock.release()
    timer.join()

    assert late_words(promised) == []
    assert "could not be followed up" not in production_logs.getvalue()


def test_a_customer_who_changes_the_request_is_no_longer_waiting_for_the_old_one(promised, fake_tms, run):
    say(promised, "no")  # asked what should change

    run()  # the outbox gets its answer for the first request

    assert late_words(promised) == []
    assert row(promised)["state"] == "open"


def test_a_message_about_something_else_does_not_cancel_what_was_promised(promised, fake_tms, run):
    assert say(promised, "hmm what").startswith(english("yes_or_no"))

    run()

    assert row(promised)["state"] == "closed"
    assert len(late_words(promised)) == 1


def test_a_yes_repeated_after_the_slot_ended_does_not_move_a_delivery_that_is_already_saved(chat, fake_tms):
    say(chat, "today morning")
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS  # the TMS books the morning, and its answer is lost
    assert say(chat, "yes") == english("not_confirmed_yet")

    reply = handle_message(chat, "yes", at(WED, 13))[0]  # the morning is over by now

    morning = {"day": replies.day_in_words("en", WED), "slot": replies.slot_in_words("en", "morning")}
    assert reply == english("done_reattempt", **morning)
    assert fake_tms.shipments["AWB1"]["next_attempt"] == {"date": WED.isoformat(), "slot": "morning"}
    assert written(fake_tms) == ["REATTEMPT_SCHEDULED"]


def test_the_key_is_deleted_once_a_late_confirmation_closes_the_last_chat(promised):
    outbox.send_pending(tms.client_for)
    assert stored_keys() == [GOOD_KEY]  # the chat is still waiting to hear

    conversation.follow_up()

    assert stored_keys() == []


def test_a_late_confirmation_does_not_need_the_tms_key(promised, fake_tms, run):
    outbox.send_pending(tms.client_for)
    forget_every_key()
    clients_before = len(fake_tms.clients)

    conversation.follow_up()

    assert row(promised)["state"] == "closed"
    assert len(fake_tms.clients) == clients_before  # the answer is read from the outbox. Nobody asks the TMS again


def test_an_address_and_a_delivery_confirmed_late_are_both_written_in_order(chat, fake_tms, run):
    say(chat, AN_ADDRESS)
    say(chat, "tomorrow evening")
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS  # the address goes through, and its answer is lost
    assert say(chat, "yes") == english("not_confirmed_yet")
    assert written(fake_tms) == ["ADDRESS_UPDATED"]  # the delivery has not been sent: it waits for the address

    run()

    assert written(fake_tms) == ["ADDRESS_UPDATED", "REATTEMPT_SCHEDULED"]
    assert row(chat)["state"] == "closed"
    assert len(late_words(chat)) == 1
    assert "booked" in late_words(chat)[0]


def test_a_second_write_that_also_gets_no_answer_is_waited_for_in_silence(chat, fake_tms, run):
    say(chat, AN_ADDRESS)
    say(chat, "tomorrow evening")
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS
    say(chat, "yes")
    outbox.send_pending(tms.client_for)  # the address is through
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS  # and now every answer about the delivery is lost

    conversation.follow_up()

    assert written(fake_tms) == ["ADDRESS_UPDATED", "REATTEMPT_SCHEDULED"]
    assert late_words(chat) == []
    assert row(chat)["state"] == "awaiting_confirmation"

    run()
    assert row(chat)["state"] == "closed"
    assert len(late_words(chat)) == 1
    assert written(fake_tms) == ["ADDRESS_UPDATED", "REATTEMPT_SCHEDULED"]


def test_a_delivery_that_can_no_longer_be_sent_is_handed_to_the_desk(chat, fake_tms):
    say(chat, AN_ADDRESS)
    say(chat, "tomorrow evening")
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS
    say(chat, "yes")
    outbox.send_pending(tms.client_for)  # the address is through
    forget_every_key()  # and there is nothing left to send the delivery with

    conversation.follow_up()

    assert written(fake_tms) == ["ADDRESS_UPDATED"]
    assert row(chat)["flagged"] == "the TMS never confirmed: reattempt"
    assert row(chat)["state"] == "open"
    assert late_words(chat) == [english("could_not_do")]


def test_after_a_no_the_same_request_again_waits_for_a_yes_of_its_own(chat, fake_tms, run):
    say(chat, AN_ADDRESS)
    say(chat, "tomorrow evening")
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS
    assert say(chat, "yes") == english("not_confirmed_yet")  # the address is written, and its answer is lost
    say(chat, "no")
    say(chat, AN_ADDRESS)
    assert say(chat, "tomorrow evening").endswith(english("is_this_correct"))  # the same request, read back again

    run()

    assert written(fake_tms) == ["ADDRESS_UPDATED"]  # no delivery is booked on the strength of the first yes
    assert row(chat)["state"] == "awaiting_confirmation"
    assert late_words(chat) == []


def test_a_slot_that_ended_while_the_address_was_going_through_is_asked_about_again(chat, fake_tms, fake_clock, run):
    say(chat, AN_ADDRESS)
    say(chat, "today morning")
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS
    assert say(chat, "yes") == english("not_confirmed_yet")

    fake_clock.ist = at(WED, 13)  # the morning is over before the address is confirmed
    run()

    assert written(fake_tms) == ["ADDRESS_UPDATED"]  # no delivery is booked for a time that has passed
    assert row(chat)["state"] == "awaiting_confirmation"
    [asked_again] = late_words(chat)
    assert asked_again.startswith(english("why_slot_over"))
    assert asked_again.endswith(english("is_this_correct"))

    run()  # the new time is a new question. It waits for a yes of its own
    assert written(fake_tms) == ["ADDRESS_UPDATED"]
    assert len(late_words(chat)) == 1

    assert "booked" in handle_message(chat, "yes", at(WED, 13))[0]
    assert fake_tms.shipments["AWB1"]["next_attempt"] == {"date": WED.isoformat(), "slot": "afternoon"}


def test_a_request_the_tms_refuses_late_is_told_to_the_customer_and_the_desk(chat, fake_tms, fake_clock, run):
    say(chat, "tomorrow evening")
    fake_tms.rate_limit_on = True
    fake_tms.use_up_this_minute()  # the TMS takes nothing for a minute
    assert say(chat, "yes") == english("not_confirmed_yet")
    assert written(fake_tms) == []

    fake_clock.ist = at(NEXT_MON, 10)  # by the time it gets through, the day asked for is in the past
    fake_clock.sleep(60)
    run()

    assert row(chat)["flagged"] == "the TMS refused: reattempt"
    assert flags(chat) == ["the TMS refused: reattempt"]
    assert row(chat)["state"] == "open"
    assert late_words(chat) == [english("could_not_book")]
    assert written(fake_tms) == []


def test_a_request_the_tms_never_answers_is_given_up_and_handed_to_the_desk(promised, fake_tms, later):
    fake_tms.lose_next_write_responses = 10_000

    later(hours=49)

    assert row(promised)["flagged"] == "the TMS never confirmed: reattempt"
    assert (row(promised)["state"], row(promised)["proposal"]) == ("open", None)
    assert late_words(promised) == [english("could_not_do")]
    assert reminders(promised) == []


def test_a_yes_after_the_tms_gave_up_is_not_told_it_will_be_confirmed(promised, fake_tms, wall):
    fake_tms.lose_next_write_responses = 10_000
    wall.forward(hours=49)
    outbox.send_pending(tms.client_for, now=wall.now)  # the outbox gives up on the step

    assert say(promised, "yes") == english("could_not_do")
    assert row(promised)["flagged"] == "the TMS never confirmed: reattempt"


def test_the_promise_survives_a_restart(promised, run):
    conversation._locks.clear()  # as after a restart: nothing is kept in memory

    run()

    assert row(promised)["state"] == "closed"


# A yes the app never got to answer
#
# The app was stopped dead while it was handling a customer's yes. The write
# was already saved in the outbox, and the chat was not saved after it. The
# outbox sends the write when the app starts again. This is the timer telling
# the customer, who said yes once and must not be asked again.


class Stopped(BaseException):
    """The process is gone. Nothing after this line of the app runs, not even its own error handling."""


def stop_the_app_during(monkeypatch, where, do, on_call=1, module=outbox):
    """Run `do` with the app stopped dead at that call of outbox.<where>. Then start again with nothing kept in memory."""
    real, calls = getattr(module, where), []

    def stop(*args, **kwargs):
        calls.append(1)
        if len(calls) == on_call:
            raise Stopped
        return real(*args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(module, where, stop)
        with pytest.raises(Stopped):
            do()
    conversation._locks.clear()
    outbox._being_sent.clear()


@pytest.fixture
def cut_off(chat, monkeypatch):
    """A chat whose customer said yes to "tomorrow evening" as the app was stopped. The write is saved and was never sent."""
    say(chat, "tomorrow evening")
    stop_the_app_during(monkeypatch, "send", lambda: say(chat, "yes"))
    return chat


def second_chat(fake_tms, first):
    """Another chat about the same failed delivery, opened after the first one booked "tomorrow evening"."""
    say(first, "tomorrow evening")
    assert "booked" in say(first, "yes")
    second, _ = conversation.start(fake_tms.ndrs["AWB1"], GOOD_KEY)
    assert second != first
    return second


def test_a_yes_cut_off_by_a_stop_is_booked_once_and_the_customer_is_told(cut_off, fake_tms, run):
    assert (row(cut_off)["state"], written(fake_tms)) == ("awaiting_confirmation", [])  # how the stop left things

    run()

    done = english("done_reattempt", day="Thursday, 24 Dec", slot="evening")
    assert row(cut_off)["state"] == "closed"
    assert history(cut_off)[-1] == {"kind": "reply_out", "detail": {"text": done, "late": True}}
    assert written(fake_tms) == ["REATTEMPT_SCHEDULED"]


def test_the_customer_whose_yes_was_cut_off_is_told_once(cut_off, later):
    for _ in range(4):
        later(minutes=1)

    assert len(late_words(cut_off)) == 1


def test_a_customer_whose_yes_was_cut_off_is_not_asked_again_and_not_flagged(cut_off, later):
    later(minutes=31)
    later(hours=3)

    assert reminders(cut_off) == []
    assert flags(cut_off) == []


def test_while_the_tms_gives_no_answer_the_customer_is_told_it_will_be_confirmed(cut_off, fake_tms, run):
    fake_tms.lose_next_write_responses = 10_000
    run()

    assert late_words(cut_off) == [english("not_confirmed_yet")]
    assert row(cut_off)["state"] == "awaiting_confirmation"
    assert row(cut_off)["promised_at"] is not None

    fake_tms.lose_next_write_responses = 0
    run()

    assert row(cut_off)["state"] == "closed"
    assert len(late_words(cut_off)) == 2 and "booked" in late_words(cut_off)[1]
    assert written(fake_tms) == ["REATTEMPT_SCHEDULED"]


def test_a_cut_off_write_with_no_answer_yet_is_tried_once_a_round_and_not_twice(cut_off, fake_tms, run):
    fake_tms.lose_next_write_responses = 10_000
    calls_before = len(fake_tms.calls)

    run()

    assert len(fake_tms.calls) - calls_before == MAX_ATTEMPTS  # the outbox's tries, and none from the timer's answer


def test_a_yes_said_again_before_the_timer_is_answered_and_the_timer_adds_nothing(cut_off, fake_tms, run):
    assert "booked" in say(cut_off, "yes")

    run()

    assert late_words(cut_off) == []
    assert written(fake_tms) == ["REATTEMPT_SCHEDULED"]


def test_a_yes_the_model_read_is_picked_up_the_same_way(chat, fake_tms, fake_model, monkeypatch, run):
    say(chat, "tomorrow evening")
    fake_model.says(answer("yes"))
    stop_the_app_during(monkeypatch, "send", lambda: say(chat, "sure, go ahead with that"))
    assert kinds(chat)[-1] == "model_call"  # the last thing on record for this chat is not the message itself

    run()

    assert row(chat)["state"] == "closed"
    assert len(late_words(chat)) == 1
    assert written(fake_tms) == ["REATTEMPT_SCHEDULED"]


def test_an_address_written_before_the_stop_is_followed_by_its_delivery(chat, fake_tms, monkeypatch, run):
    say(chat, AN_ADDRESS)
    say(chat, "tomorrow evening")
    # The address goes through. The app stops before the delivery is even saved.
    stop_the_app_during(monkeypatch, "submit", lambda: say(chat, "yes"), on_call=2)
    assert written(fake_tms) == ["ADDRESS_UPDATED"]

    run()

    assert written(fake_tms) == ["ADDRESS_UPDATED", "REATTEMPT_SCHEDULED"]
    assert row(chat)["state"] == "closed"
    assert len(late_words(chat)) == 1 and "booked" in late_words(chat)[0]


def test_a_yes_stopped_before_its_write_was_saved_is_not_made_up_by_the_timer(chat, fake_tms, monkeypatch, later):
    say(chat, "tomorrow evening")
    stop_the_app_during(monkeypatch, "submit", lambda: say(chat, "yes"))

    later(minutes=1)

    # Nothing saved says the message was a yes. The read-back still stands, and the reminder repeats it.
    assert late_words(chat) == []
    assert written(fake_tms) == []
    assert row(chat)["state"] == "awaiting_confirmation"
    later(minutes=31)
    assert len(reminders(chat)) == 1


def test_a_message_cut_off_before_any_read_back_is_left_alone(chat, fake_tms, monkeypatch, run, production_logs):
    stop_the_app_during(monkeypatch, "next_step", lambda: say(chat, "tomorrow evening"), module=conversation.policy)

    run()

    assert late_words(chat) == []
    assert (row(chat)["state"], written(fake_tms)) == ("open", [])
    assert "could not be followed up" not in production_logs.getvalue()


def test_a_read_back_nobody_has_answered_is_not_answered_for_the_customer(chat, fake_tms, run):
    second = second_chat(fake_tms, chat)
    say(second, "tomorrow evening")
    assert row(second)["state"] == "awaiting_confirmation"

    run()

    # The outbox holds exactly this booking, but in this chat the customer has not said yes to it.
    assert late_words(second) == []
    assert row(second)["state"] == "awaiting_confirmation"


def test_a_message_cut_off_in_a_chat_asking_for_something_else_is_not_taken_for_a_yes(chat, fake_tms, monkeypatch, run):
    second = second_chat(fake_tms, chat)
    say(second, "tomorrow morning")
    assert row(second)["state"] == "awaiting_confirmation"
    stop_the_app_during(monkeypatch, "submit", lambda: say(second, "yes"))

    run()

    # The write in the outbox is the evening. Nothing saved says this chat's morning was agreed to.
    assert late_words(second) == []
    assert flags(second) == []
    assert written(fake_tms) == ["REATTEMPT_SCHEDULED"]


def test_a_message_the_desk_has_not_answered_yet_is_not_taken_for_a_lost_yes(chat, fake_tms, run):
    second = second_chat(fake_tms, chat)
    say(second, "tomorrow evening")
    assert conversation.take_over(second, TENANT, "desk@dellivery.example") == "done"
    assert handle_message(second, "hello, anyone there?") == []  # a person has the chat, so the assistant is silent

    run()

    assert late_words(second) == []
    assert row(second)["state"] == "awaiting_confirmation"


def test_a_customer_already_told_it_will_be_confirmed_is_not_told_twice(promised, fake_tms, monkeypatch, run):
    fake_tms.lose_next_write_responses = 10_000
    stop_the_app_during(monkeypatch, "send", lambda: say(promised, "yes"))

    run()

    assert late_words(promised) == []
    assert row(promised)["promised_at"] is not None


def test_a_yes_that_is_still_being_handled_is_not_taken_for_a_lost_one(cut_off, production_logs):
    outbox.send_pending(tms.client_for)  # the write is through
    lock = conversation._lock_for(cut_off)
    lock.acquire()  # as a yes does for as long as it is being handled
    timer = threading.Thread(target=conversation.follow_up)
    timer.start()
    time.sleep(0.3)  # the timer has found the chat and is waiting for its turn
    with db.transaction() as connection:  # the yes is answered, and the chat is closed
        connection.execute("UPDATE conversations SET state = 'closed' WHERE id = ?", (cut_off,))
    lock.release()
    timer.join()

    assert late_words(cut_off) == []
    assert "could not be followed up" not in production_logs.getvalue()
