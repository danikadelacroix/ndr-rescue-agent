"""What the two eval endpoints promise, whatever goes wrong behind them.

    200   it worked. A booking is called booked only after the TMS confirmed it
    401   the TMS will not take this API key
    404   no such failed delivery, or no such conversation
    422   the body is not the JSON asked for
    503   the TMS gave no answer in time, or something broke on our side.
          Nothing was done, and the same call can be sent again

Never a 500, and never a wait longer than the request's time budget.

Every test starts on Wednesday 23 Dec 2026 at 10:00 in India.
"""

import json
import sqlite3
import time
from contextlib import contextmanager

import httpx2
import pytest
from fastapi.testclient import TestClient

from app import background, config, conversation, db, outbox, reader, replies, tms
from app.main import app
from tests.fake_tms import GOOD_KEY
from tests.times import TOMORROW

client = TestClient(app)
TENANT = tms.tenant_of(GOOD_KEY)
ANOTHER_ADDRESS = "Flat 5, Sunrise Towers, near Petrol Pump, pincode 400021"


@pytest.fixture(autouse=True)
def app_talks_to_the_fake_tms(fake_tms):
    """Asking for fake_tms is what points the app at it."""


def start(awb="AWB1", key=GOOD_KEY):
    return client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})


def send(conversation_id, text):
    return client.post(f"/api/eval/conversations/{conversation_id}/messages", json={"text": text})


def say(conversation_id, text):
    response = send(conversation_id, text)
    assert response.status_code == 200
    return response.json()["messages"][0]["text"]


@pytest.fixture
def chat():
    return start().json()["conversation_id"]


def row(conversation_id):
    with db.transaction() as connection:
        return connection.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()


def history(conversation_id):
    """Every event of one conversation, oldest first."""
    with db.transaction() as connection:
        rows = connection.execute("SELECT kind, detail FROM events WHERE conversation_id = ? ORDER BY id", (conversation_id,)).fetchall()
    return [{"kind": row["kind"], "detail": json.loads(row["detail"])} for row in rows]


def kinds(conversation_id):
    return [event["kind"] for event in history(conversation_id)]


def tms_answers(monkeypatch, handler):
    """Every TMS client the app makes gets its answers from this function."""
    monkeypatch.setattr(tms, "client_for", lambda key: tms.TmsClient("http://tms.test", key, transport=httpx2.MockTransport(handler)))


@pytest.fixture
def database(monkeypatch):
    """Lets a test make the database fail. Transactions are counted from 1, from the moment this is asked for."""

    class Faults:
        count = 0
        fails_on: set[int] = set()  # these transactions fail
        fails_from: int | None = None  # this one and every one after it fails

    real = db.transaction

    @contextmanager
    def transaction():
        Faults.count += 1
        if Faults.count in Faults.fails_on or (Faults.fails_from and Faults.count >= Faults.fails_from):
            raise sqlite3.OperationalError("database is locked")
        with real() as connection:
            yield connection

    monkeypatch.setattr(db, "transaction", transaction)
    return Faults


# Starting a conversation


def test_a_good_start_is_a_200_with_an_id_and_an_opener():
    response = start()

    assert response.status_code == 200
    assert response.json()["conversation_id"]
    assert "STOP" in response.json()["messages"][0]["text"]


def test_an_awb_the_tms_does_not_know_is_a_404():
    assert start(awb="NO-SUCH-AWB").status_code == 404


@pytest.mark.parametrize("status", [401, 403])
def test_a_key_the_tms_will_not_take_is_a_401(monkeypatch, status):
    tms_answers(monkeypatch, lambda request: httpx2.Response(status, json={"error": {"code": "NO", "message": "no"}}))

    assert start().status_code == 401


@pytest.mark.parametrize("status", [400, 404, 414, 422])
def test_any_other_refusal_of_the_lookup_means_there_is_no_such_delivery(monkeypatch, status):
    tms_answers(monkeypatch, lambda request: httpx2.Response(status, json={"error": {"code": "NO", "message": "no"}}))

    assert start().status_code == 404


@pytest.mark.parametrize("key", ["ключ", "two\nlines", "a\ttab", "nul\x00byte"])
def test_a_key_that_could_never_be_sent_is_a_401_and_the_tms_is_not_asked(fake_tms, key):
    assert start(key=key).status_code == 401
    assert fake_tms.calls == []


@pytest.mark.parametrize("awb", ["", "  "])
def test_an_empty_awb_is_a_404_and_opens_no_chat_about_some_other_delivery(fake_tms, awb):
    # Asked with an empty AWB, the real TMS lists every failed delivery on the account.
    assert start(awb=awb).status_code == 404
    with db.transaction() as connection:
        assert connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 0


def test_a_record_the_tms_sends_for_a_different_awb_is_not_used(monkeypatch):
    other = {"data": [{"awb": "SOMEONE-ELSE", "ndr_id": "NDR-9", "customer": {"name": "Ravi"}}]}
    tms_answers(monkeypatch, lambda request: httpx2.Response(200, json=other))

    assert start(awb="AWB1").status_code == 404
    with db.transaction() as connection:
        assert connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 0


def test_an_awb_too_long_to_be_real_is_a_404_and_the_tms_is_not_asked(fake_tms):
    assert start(awb="A" * 100_000).status_code == 404
    assert fake_tms.calls == []


def test_when_the_tms_gives_no_answer_the_start_is_a_503_that_can_be_sent_again(fake_tms):
    fake_tms.fail_next_reads = 100

    response = start()

    assert response.status_code == 503
    assert response.headers["retry-after"]
    assert "detail" in response.json()
    fake_tms.fail_next_reads = 0
    assert start().status_code == 200


def test_a_start_waits_no_longer_than_the_request_budget(fake_tms, fake_clock, monkeypatch):
    monkeypatch.setattr(config, "REQUEST_BUDGET_SECONDS", 20)
    fake_tms.rate_limit_on = True
    fake_tms.use_up_this_minute(seconds_ago=29)  # the TMS says: wait 31 seconds

    assert start().status_code == 503
    assert sum(fake_clock.sleeps) < 20


@pytest.mark.parametrize("body", [{}, {"data": None}, {"data": "text"}, {"data": [7]}, {"data": [[]]}, {"data": [{}]}])
def test_an_answer_from_the_tms_in_a_shape_we_do_not_know_is_a_404(monkeypatch, body):
    tms_answers(monkeypatch, lambda request: httpx2.Response(200, json=body))

    assert start().status_code == 404


def test_an_answer_from_the_tms_that_is_not_a_json_object_counts_as_no_answer(monkeypatch):
    tms_answers(monkeypatch, lambda request: httpx2.Response(200, json=["not", "an", "object"]))

    assert start().status_code == 503


def remove(*path):
    def change(ndr):
        for step in path[:-1]:
            ndr = ndr[step]
        del ndr[path[-1]]

    return change


def put(value, *path):
    def change(ndr):
        for step in path[:-1]:
            ndr = ndr[step]
        ndr[path[-1]] = value

    return change


ORDERS_WITH_PARTS_MISSING = {
    "no items": put([], "items"),
    "items left out": remove("items"),
    "item with no name": put([{}], "items"),
    "items is not a list": put("Kurta", "items"),
    "no customer": remove("customer"),
    "customer is not a record": put("Asha", "customer"),
    "name is empty": put(None, "customer", "name"),
    "name is blank": put("   ", "customer", "name"),
    "name is not text": put({"first": "Asha"}, "customer", "name"),
    "no brand": remove("brand"),
    "brand is empty": put(None, "brand"),
    "no address": put(None, "address"),
    "address is not a record": put("12 Lake Road", "address"),
    "no reason": remove("reason_code"),
    "a reason we do not know": put("SOMETHING_NEW", "reason_code"),
    "reason is not text": put(["CUSTOMER_NOT_REACHABLE"], "reason_code"),
    "language is a number": put(7, "customer", "preferred_language"),
}


@pytest.mark.parametrize("change", ORDERS_WITH_PARTS_MISSING.values(), ids=ORDERS_WITH_PARTS_MISSING.keys())
def test_an_order_with_parts_missing_still_gets_a_clean_opener(fake_tms, change):
    change(fake_tms.add_ndr("ODD"))

    response = start(awb="ODD")

    assert response.status_code == 200
    opener = response.json()["messages"][0]["text"]
    for leftover in ("None", "{", "}", "()", "( )", "  ", " ,", "[", "'"):
        assert leftover not in opener
    assert "Dellivery" in opener
    assert opener.endswith(tuple(replies.STOP_LINE.values()))  # in whichever language the order opens in


def test_a_chat_about_an_order_with_parts_missing_can_still_book(fake_tms):
    fake_tms.add_ndr("ODD").update(items=[], brand=None, customer={})
    conversation_id = start(awb="ODD").json()["conversation_id"]

    say(conversation_id, "tomorrow evening")

    assert "booked" in say(conversation_id, "yes")
    assert fake_tms.shipments["ODD"]["next_attempt"] == {"date": TOMORROW, "slot": "evening"}


@pytest.mark.parametrize("change", [remove("ndr_id"), put(None, "ndr_id"), put("", "ndr_id"), put({"a": 1}, "ndr_id"), remove("awb")])
def test_an_order_with_no_id_or_no_awb_cannot_be_used_and_is_a_404(fake_tms, change):
    change(fake_tms.add_ndr("ODD"))

    assert start(awb="ODD").status_code == 404


def test_an_order_whose_id_is_a_number_is_taken_as_text(fake_tms):
    fake_tms.add_ndr("ODD")["ndr_id"] = 4711

    conversation_id = start(awb="ODD").json()["conversation_id"]

    assert row(conversation_id)["ndr_id"] == "4711"


@pytest.mark.parametrize("body", [b"hello", b"[1, 2]", b"{}", b'{"awb": 5, "tms_api_key": "k"}', b'{"awb": "AWB1"}'])
def test_a_start_whose_body_is_not_the_json_asked_for_is_a_422(body):
    response = client.post("/api/eval/conversations", content=body, headers={"content-type": "application/json"})

    assert response.status_code == 422


def test_if_the_database_fails_during_a_start_the_answer_is_a_503(database):
    database.fails_from = 1

    response = start()

    assert response.status_code == 503
    assert response.json() == {"detail": "Something went wrong on our side. Please try again."}


# A message: the statuses


def test_a_message_to_a_conversation_that_is_not_there_is_a_404():
    assert send("no-such-conversation", "hello").status_code == 404


@pytest.mark.parametrize("body", [b"hello", b"{}", b'{"text": null}', b'{"text": 5}', b'["tomorrow"]'])
def test_a_message_whose_body_is_not_the_json_asked_for_is_a_422(chat, body):
    response = client.post(f"/api/eval/conversations/{chat}/messages", content=body, headers={"content-type": "application/json"})

    assert response.status_code == 422


@pytest.mark.parametrize("text", ["", "   \n\t ", "kal\x00 shaam\x07", "👍", "\ud800 kal".encode("utf-8", "surrogatepass").decode("utf-8", "replace")])
def test_a_message_with_nothing_readable_in_it_still_gets_a_200(chat, text):
    assert send(chat, text).status_code == 200


@pytest.mark.parametrize("broken_from", [1, 2, 3])
def test_if_the_message_cannot_be_put_on_record_the_answer_is_a_503_and_nothing_was_done(chat, fake_tms, database, broken_from):
    before = kinds(chat)
    database.count, database.fails_from = 0, broken_from

    response = send(chat, "tomorrow evening")

    assert response.status_code == 503
    assert response.headers["retry-after"]
    database.fails_from = None
    assert kinds(chat) == before
    assert row(chat)["state"] == "open"
    # Sent again once the database is back, it works.
    assert "Is this correct?" in say(chat, "tomorrow evening")


def test_wherever_in_a_message_the_database_goes_down_the_answer_is_a_503_and_never_a_500(chat, database):
    # A message that only asks something back uses four transactions: two to load the chat,
    # one to put the message on record, one to save. When the save fails, flagging the chat fails too.
    for broken_from in range(1, 5):
        database.count, database.fails_from = 0, broken_from
        assert send(chat, "tomorrow evening").status_code == 503


# A message: an error while acting on it


def broken_step(*arguments):
    raise RuntimeError("could not reach 98765 43210 or asha@example.com")


def test_an_error_while_acting_on_a_message_gets_a_holding_reply_and_never_a_500(chat, fake_tms, monkeypatch):
    monkeypatch.setitem(conversation.STEPS, "collect", broken_step)

    response = send(chat, "tomorrow evening")

    assert response.status_code == 200
    assert response.json() == {"messages": [{"text": replies.say("en", "trouble")}]}


def test_the_holding_reply_promises_nothing_and_shows_nothing_of_the_error(chat, monkeypatch):
    monkeypatch.setitem(conversation.STEPS, "collect", broken_step)

    reply = say(chat, "tomorrow evening")

    for word in ("booked", "confirm", "98765", "asha@", "RuntimeError", "Traceback"):
        assert word not in reply


def test_after_an_error_the_desk_is_told_and_the_chat_is_as_it_was(chat, fake_tms, monkeypatch):
    say(chat, "tomorrow evening")
    calls_before = len(fake_tms.calls)
    monkeypatch.setitem(conversation.STEPS, "confirm", broken_step)

    say(chat, "yes")

    saved = row(chat)
    assert saved["flagged"] == "something went wrong while handling a message"
    assert (saved["state"], saved["proposal"], saved["proposed_date"]) == ("awaiting_confirmation", "reattempt", TOMORROW)
    assert kinds(chat)[-3:] == ["message_in", "flagged", "reply_out"]
    flagged = history(chat)[-2]
    assert flagged["detail"] == {"reason": "something went wrong while handling a message", "error": "RuntimeError"}
    assert len(fake_tms.calls) == calls_before  # nothing was sent to the TMS


def test_the_holding_reply_is_in_the_language_of_the_chat(fake_tms, monkeypatch):
    fake_tms.add_ndr("HI", language="hi")
    conversation_id = start(awb="HI").json()["conversation_id"]
    monkeypatch.setitem(conversation.STEPS, "collect", broken_step)

    assert say(conversation_id, "कल शाम को") == replies.say("hi", "trouble")


def test_a_chat_carries_on_after_an_error(chat, fake_tms, monkeypatch):
    with monkeypatch.context() as for_one_message:
        for_one_message.setitem(conversation.STEPS, "collect", broken_step)
        say(chat, "tomorrow evening")

    assert "Is this correct?" in say(chat, "tomorrow evening")
    assert "booked" in say(chat, "yes")
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1


def test_an_error_while_the_message_is_being_read_gets_the_holding_reply(chat, monkeypatch):
    monkeypatch.setattr(reader, "read", broken_step)

    assert say(chat, "tomorrow evening") == replies.say("en", "trouble")


def test_an_error_after_the_tms_confirmed_is_not_called_booked_and_the_next_yes_does_not_book_twice(chat, fake_tms, monkeypatch):
    say(chat, "tomorrow evening")
    with monkeypatch.context() as for_one_message:
        for_one_message.setattr(conversation, "_save", broken_step)
        reply = say(chat, "yes")

    assert reply == replies.say("en", "trouble")
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1  # the TMS did book it

    assert "booked" in say(chat, "yes")
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1
    assert row(chat)["state"] == "closed"


def test_a_passing_database_error_in_the_middle_of_a_message_gets_the_holding_reply(chat, database):
    database.count, database.fails_on = 0, {4}  # 1 and 2 load the chat, 3 puts the message on record

    assert say(chat, "tomorrow evening") == replies.say("en", "trouble")
    assert row(chat)["flagged"] == "something went wrong while handling a message"


def test_an_error_while_opting_out_still_stops_the_messages(chat, fake_tms, monkeypatch):
    with monkeypatch.context() as for_one_message:
        for_one_message.setattr(outbox, "submit", broken_step)
        reply = say(chat, "STOP")

    assert reply == replies.say("en", "opted_out")
    saved = row(chat)
    assert saved["state"] == "opted_out"
    assert saved["flagged"] == "opt-out not sent to the TMS"
    assert send(chat, "hello?").json() == {"messages": []}


def test_an_error_in_a_chat_that_has_opted_out_sends_nothing(chat, monkeypatch):
    say(chat, "STOP")
    monkeypatch.setitem(conversation.STEPS, "stay_silent", broken_step)

    assert send(chat, "are you there").json() == {"messages": []}


def test_an_error_is_logged_through_the_mask(chat, monkeypatch, production_logs):
    monkeypatch.setitem(conversation.STEPS, "collect", broken_step)

    say(chat, "tomorrow evening")

    logged = production_logs.getvalue()
    assert "a message could not be handled" in logged
    assert "RuntimeError: could not reach [phone] or [email]" in logged
    assert "98765" not in logged and "asha@" not in logged


def test_an_error_nothing_else_caught_is_a_503_with_a_plain_body_and_a_masked_log_line(monkeypatch, production_logs):
    monkeypatch.setattr(conversation, "start", broken_step)

    response = start()

    assert response.status_code == 503
    assert response.headers["retry-after"]
    assert response.json() == {"detail": "Something went wrong on our side. Please try again."}
    logged = production_logs.getvalue()
    assert "POST /api/eval/conversations" in logged
    assert "RuntimeError: could not reach [phone] or [email]" in logged
    assert "98765" not in logged and "asha@" not in logged


def test_the_testers_api_key_is_in_no_log_line_when_a_start_fails(monkeypatch, production_logs):
    monkeypatch.setattr(conversation, "start", broken_step)

    start(key=GOOD_KEY)

    assert GOOD_KEY not in production_logs.getvalue()


# A message: the time budget


def test_a_booking_the_tms_cannot_confirm_in_time_is_answered_within_the_budget_and_finished_later(chat, fake_tms, fake_clock):
    say(chat, "tomorrow evening")
    fake_tms.rate_limit_on = True
    fake_tms.use_up_this_minute()  # the TMS will take nothing for a minute, which is longer than the budget
    asked_at = fake_clock.now()

    reply = say(chat, "yes")

    assert fake_clock.now() - asked_at < config.REQUEST_BUDGET_SECONDS
    assert reply == replies.say("en", "not_confirmed_yet")
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 0

    fake_clock.sleep(60)
    background.run_once()
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1
    assert "booked" in say(chat, "yes")
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1


def test_a_second_tms_call_gets_only_what_the_first_left_of_the_budget(chat, fake_tms, fake_clock, monkeypatch):
    say(chat, ANOTHER_ADDRESS)
    say(chat, "tomorrow evening")  # read back: the new address and the new day, two writes on a yes
    real_write = fake_tms._write

    def write_then_fill_the_minute(parts, request):
        answer = real_write(parts, request)
        fake_tms.use_up_this_minute(seconds_ago=29)  # the next call must wait 31 seconds
        return answer

    monkeypatch.setattr(fake_tms, "_write", write_then_fill_the_minute)
    fake_tms.rate_limit_on = True
    fake_tms.use_up_this_minute(seconds_ago=29)  # and so must the first
    asked_at = fake_clock.now()

    reply = say(chat, "yes")

    waited = fake_clock.now() - asked_at
    assert 31 <= waited < config.REQUEST_BUDGET_SECONDS  # the first wait was sat out, the second was not started
    assert reply == replies.say("en", "not_confirmed_yet")
    assert fake_tms.events("AWB1", "ADDRESS_UPDATED") == 1
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 0

    fake_clock.sleep(60)
    background.run_once()
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1


def test_a_request_that_starts_with_its_time_used_up_answers_at_once_and_writes_later(chat, fake_tms, fake_clock, monkeypatch):
    say(chat, "tomorrow evening")
    monkeypatch.setattr(config, "REQUEST_BUDGET_SECONDS", -1)  # as if waiting for its turn took a second more than the budget

    reply = say(chat, "yes")

    assert reply == replies.say("en", "not_confirmed_yet")
    assert fake_clock.sleeps == []
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 0
    background.run_once()
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1


def test_a_pincode_check_that_runs_out_of_time_says_so_and_does_not_call_the_pincode_wrong(chat, fake_tms):
    fake_tms.rate_limit_on = True
    fake_tms.use_up_this_minute()

    reply = say(chat, ANOTHER_ADDRESS)

    assert reply == replies.say("en", "pincode_not_checked")


def test_an_opt_out_the_tms_cannot_take_in_time_is_still_obeyed_and_sent_later(chat, fake_tms, fake_clock):
    fake_tms.rate_limit_on = True
    fake_tms.use_up_this_minute()
    asked_at = fake_clock.now()

    assert say(chat, "STOP") == replies.say("en", "opted_out")
    assert fake_clock.now() - asked_at < config.REQUEST_BUDGET_SECONDS
    assert fake_tms.shipments["AWB1"]["opted_out"] is False

    fake_clock.sleep(60)
    background.run_once()
    assert fake_tms.shipments["AWB1"]["opted_out"] is True


# A message: its length


def test_a_message_longer_than_a_chat_app_allows_is_not_read(chat, fake_tms, fake_model, monkeypatch):
    monkeypatch.setattr(reader, "read", broken_step)  # reading it at all would fail this test
    essay = "please come tomorrow evening " * 2000

    reply = say(chat, essay)

    assert reply == replies.say("en", "help")
    assert fake_model.prompts == []
    assert row(chat)["state"] == "open"
    assert row(chat)["proposed_date"] is None


def test_only_the_start_of_a_message_that_is_too_long_is_kept(chat):
    say(chat, "x" * 1_000_000)

    message_in = [event for event in history(chat) if event["kind"] == "message_in"][-1]
    assert message_in["detail"] == {"text": "x" * conversation.LONGEST_MESSAGE, "cut": True}


def test_a_message_of_exactly_the_longest_length_is_read(chat):
    text = "tomorrow evening" + " " * (conversation.LONGEST_MESSAGE - len("tomorrow evening"))

    assert "Is this correct?" in say(chat, text)


def test_a_message_one_character_longer_than_that_is_not_read(chat):
    text = "tomorrow evening" + " " * (conversation.LONGEST_MESSAGE + 1 - len("tomorrow evening"))

    assert say(chat, text) == replies.say("en", "help")


def test_a_second_message_that_is_too_long_flags_the_chat(chat):
    say(chat, "a" * 5000)
    say(chat, "b" * 5000)

    assert row(chat)["flagged"] == "could not understand the customer"


def test_a_message_as_long_as_is_allowed_is_read_quickly(chat):
    worst = "9 " * (conversation.LONGEST_MESSAGE // 2)  # the slowest shape found for the word rules
    began = time.perf_counter()

    send(chat, worst)

    assert time.perf_counter() - began < 3


# What stays true


def test_no_status_is_ever_a_500_across_every_kind_of_trouble(chat, fake_tms, database, monkeypatch):
    seen = set()
    for text in ["tomorrow evening", "yes", "STOP", "", "x" * 10_000, ANOTHER_ADDRESS]:
        for broken_from in (None, 1, 4, 6):
            database.count, database.fails_from = 0, broken_from
            seen.add(send(chat, text).status_code)
            seen.add(start(awb="AWB1").status_code)
            seen.add(start(awb="NOPE").status_code)
    database.fails_from = None
    fake_tms.fail_next_reads = 10_000
    seen.add(start().status_code)

    assert seen == {200, 404, 503}
