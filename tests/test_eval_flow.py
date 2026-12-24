import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import background, config, conversation, db, keys, outbox
from app.main import app
from app.tms import MAX_ATTEMPTS
from tests.fake_tms import GOOD_KEY
from tests.times import TOMORROW

client = TestClient(app)


@pytest.fixture(autouse=True)
def app_talks_to_the_fake_tms(fake_tms):
    """Asking for fake_tms is what points the app at it."""


def start(awb="AWB1", key=GOOD_KEY):
    return client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})


def say(conversation_id, text):
    response = client.post(f"/api/eval/conversations/{conversation_id}/messages", json={"text": text})
    assert response.status_code == 200
    return response.json()["messages"][0]["text"]


def bookings(fake_tms):
    return fake_tms.events("AWB1", "REATTEMPT_SCHEDULED")


def test_start_returns_an_opening_message():
    response = start()

    assert response.status_code == 200
    opener = response.json()["messages"][0]["text"]
    assert response.json()["conversation_id"]
    assert "Wakefit" in opener
    assert "STOP" in opener


def test_reattempt_is_booked_only_after_yes(fake_tms):
    conversation_id = start().json()["conversation_id"]

    reply = say(conversation_id, "Please come tomorrow evening")
    assert "Is this correct?" in reply
    assert bookings(fake_tms) == 0

    reply = say(conversation_id, "Yes, correct")
    assert "booked" in reply
    assert bookings(fake_tms) == 1
    assert fake_tms.shipments["AWB1"]["next_attempt"] == {"date": TOMORROW, "slot": "evening"}


def test_lost_write_response_does_not_book_twice(fake_tms):
    conversation_id = start().json()["conversation_id"]
    say(conversation_id, "tomorrow morning")
    fake_tms.lose_next_write_responses = 1

    reply = say(conversation_id, "yes")

    first_key, second_key = fake_tms.write_keys
    assert first_key == second_key  # sent again with the same idempotency key
    assert bookings(fake_tms) == 1
    assert "booked" in reply


def test_an_unconfirmed_booking_is_not_called_booked_and_is_finished_later(fake_tms):
    conversation_id = start().json()["conversation_id"]
    say(conversation_id, "tomorrow morning")
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS  # every try in this request loses its answer

    reply = say(conversation_id, "yes")
    assert "booked" not in reply
    assert "will confirm" in reply

    background.run_once()  # the timer job sends the saved step again
    reply = say(conversation_id, "yes")

    assert "booked" in reply
    assert bookings(fake_tms) == 1
    assert len(set(fake_tms.write_keys)) == 1


def test_a_second_conversation_cannot_change_a_booking(fake_tms):
    first = start().json()["conversation_id"]
    say(first, "tomorrow morning")
    say(first, "yes")

    second = start().json()["conversation_id"]
    say(second, "tomorrow evening")
    reply = say(second, "yes")

    assert "already has a request on it" in reply
    assert bookings(fake_tms) == 1
    assert fake_tms.shipments["AWB1"]["next_attempt"] == {"date": TOMORROW, "slot": "morning"}


def test_two_conversations_asking_for_the_same_slot_book_once(fake_tms):
    first = start().json()["conversation_id"]
    say(first, "tomorrow morning")
    second = start().json()["conversation_id"]  # a new chat, because the first has been answered
    say(second, "tomorrow morning")
    assert second != first

    assert "booked" in say(first, "yes")
    assert "booked" in say(second, "yes")

    assert bookings(fake_tms) == 1
    assert len(fake_tms.write_keys) == 1  # the second yes found the saved step and sent nothing


def test_second_yes_writes_nothing_more(fake_tms):
    conversation_id = start().json()["conversation_id"]
    say(conversation_id, "tomorrow morning")
    say(conversation_id, "yes")

    reply = say(conversation_id, "yes")

    assert "already booked" in reply
    assert len(fake_tms.write_keys) == 1


def test_no_then_a_new_slot_books_the_new_slot(fake_tms):
    conversation_id = start().json()["conversation_id"]
    say(conversation_id, "tomorrow morning")
    say(conversation_id, "no")
    say(conversation_id, "tomorrow afternoon")

    say(conversation_id, "yes")

    assert bookings(fake_tms) == 1
    assert fake_tms.shipments["AWB1"]["next_attempt"] == {"date": TOMORROW, "slot": "afternoon"}


def test_unclear_message_asks_again_and_writes_nothing(fake_tms):
    conversation_id = start().json()["conversation_id"]

    reply = say(conversation_id, "hello?")

    assert "day" in reply
    assert fake_tms.write_keys == []


def test_failed_reads_are_retried(fake_tms):
    fake_tms.fail_next_reads = 2

    assert start().status_code == 200


def test_unknown_awb_gives_404():
    assert start(awb="NO-SUCH-AWB").status_code == 404


def test_rejected_key_gives_401():
    assert start(key="wrong-key").status_code == 401


def test_unknown_conversation_gives_404():
    response = client.post("/api/eval/conversations/nope/messages", json={"text": "hi"})

    assert response.status_code == 404


# Chats are saved in the database


def restart():
    """What a restart is to the app: everything in memory is gone, then the start-up job runs."""
    conversation._locks.clear()
    outbox._being_sent.clear()
    background.run_once()


def stored_keys():
    with db.transaction() as connection:
        return [row["api_key"] for row in connection.execute("SELECT api_key FROM tms_keys")]


def test_a_chat_carries_on_after_a_restart(fake_tms):
    conversation_id = start().json()["conversation_id"]
    say(conversation_id, "tomorrow evening")

    restart()
    reply = say(conversation_id, "yes")

    assert "booked" in reply
    assert fake_tms.shipments["AWB1"]["next_attempt"] == {"date": TOMORROW, "slot": "evening"}


def test_a_restart_before_the_tms_confirms_still_books_once(fake_tms):
    conversation_id = start().json()["conversation_id"]
    say(conversation_id, "tomorrow evening")
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS
    assert "will confirm" in say(conversation_id, "yes")

    restart()

    assert "booked" in say(conversation_id, "yes")
    assert bookings(fake_tms) == 1


def test_a_second_start_before_any_reply_returns_the_same_chat():
    first = start().json()
    second = start().json()

    assert second["conversation_id"] == first["conversation_id"]
    assert second["messages"] == first["messages"]


def test_a_second_start_after_a_reply_opens_a_new_chat():
    first = start().json()["conversation_id"]
    say(first, "hello?")

    assert start().json()["conversation_id"] != first


def test_the_api_key_is_kept_while_a_chat_is_open_and_deleted_when_it_closes():
    conversation_id = start().json()["conversation_id"]
    say(conversation_id, "tomorrow evening")
    assert stored_keys() == [GOOD_KEY]

    say(conversation_id, "yes")

    assert stored_keys() == []


def test_the_api_key_is_deleted_when_the_customer_opts_out():
    conversation_id = start().json()["conversation_id"]
    assert stored_keys() == [GOOD_KEY]

    say(conversation_id, "STOP")

    assert stored_keys() == []


def test_one_chat_closing_does_not_take_the_key_from_another_that_is_still_open(fake_tms):
    fake_tms.add_ndr("AWB2")
    still_open = start("AWB2").json()["conversation_id"]
    closing = start().json()["conversation_id"]
    say(closing, "tomorrow evening")
    say(closing, "yes")
    assert stored_keys() == [GOOD_KEY]

    say(still_open, "tomorrow morning")

    assert "booked" in say(still_open, "yes")
    assert stored_keys() == []


def test_a_chat_left_for_48_hours_loses_its_key_and_can_no_longer_book(fake_tms):
    conversation_id = start().json()["conversation_id"]
    say(conversation_id, "tomorrow evening")

    with db.transaction() as connection:
        keys.forget_unneeded(connection, now=datetime.now(timezone.utc) + timedelta(hours=49))
    reply = say(conversation_id, "yes")

    assert stored_keys() == []
    assert "timed out" in reply
    assert fake_tms.write_keys == []


def test_a_finished_chat_leaves_no_copy_of_the_api_key_on_disk():
    reader = sqlite3.connect(config.DATABASE_PATH)  # keeps the log file from clearing on its own
    reader.execute("SELECT count(*) FROM events").fetchall()
    conversation_id = start().json()["conversation_id"]
    say(conversation_id, "tomorrow evening")
    say(conversation_id, "yes")

    background.run_once()

    folder = Path(config.DATABASE_PATH).parent
    assert not any(GOOD_KEY.encode() in file.read_bytes() for file in folder.iterdir())
    reader.close()


def test_the_timer_job_deletes_the_key_of_a_chat_left_for_48_hours():
    conversation_id = start().json()["conversation_id"]
    say(conversation_id, "tomorrow evening")

    background.run_once()
    assert stored_keys() == [GOOD_KEY]  # still in use

    background.run_once(now=datetime.now(timezone.utc) + timedelta(hours=49))
    assert stored_keys() == []


def test_every_tms_client_the_app_opens_is_closed_again(fake_tms):
    conversation_id = start().json()["conversation_id"]
    say(conversation_id, "tomorrow evening")
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS
    say(conversation_id, "yes")
    background.run_once()

    assert len(fake_tms.clients) == 3  # one for the start, one for the yes, one for the timer's resend
    assert all(client._http.is_closed for client in fake_tms.clients)  # a closed client no longer holds the key
