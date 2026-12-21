from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import eval_api, tms
from app.conversation import IST
from app.main import app
from app.tms import TmsClient
from tests.fake_tms import GOOD_KEY, FakeTms

client = TestClient(app)


@pytest.fixture
def fake_tms(monkeypatch):
    """Point the app at a fake TMS and skip the waits between retries."""
    fake = FakeTms()
    monkeypatch.setattr(
        eval_api,
        "make_tms_client",
        lambda api_key: TmsClient("http://tms.test", api_key, transport=fake.transport()),
    )
    monkeypatch.setattr(tms.time, "sleep", lambda seconds: None)
    return fake


def start(awb="AWB1", key=GOOD_KEY):
    return client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})


def say(conversation_id, text):
    response = client.post(f"/api/eval/conversations/{conversation_id}/messages", json={"text": text})
    assert response.status_code == 200
    return response.json()["messages"][0]["text"]


def tomorrow():
    return (datetime.now(IST) + timedelta(days=1)).date().isoformat()


def test_start_returns_an_opening_message(fake_tms):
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
    assert fake_tms.timeline == []

    reply = say(conversation_id, "Yes, correct")
    assert "booked" in reply
    assert fake_tms.timeline == [{"date": tomorrow(), "slot": "evening"}]


def test_lost_write_response_does_not_book_twice(fake_tms):
    conversation_id = start().json()["conversation_id"]
    say(conversation_id, "tomorrow morning")
    fake_tms.lose_next_write_response = True

    reply = say(conversation_id, "yes")

    first, second = fake_tms.write_requests
    assert first[0] == second[0]  # sent again with the same idempotency key
    assert len(fake_tms.timeline) == 1  # booked once
    assert "booked" in reply


def test_second_yes_writes_nothing_more(fake_tms):
    conversation_id = start().json()["conversation_id"]
    say(conversation_id, "tomorrow morning")
    say(conversation_id, "yes")

    reply = say(conversation_id, "yes")

    assert "already booked" in reply
    assert len(fake_tms.write_requests) == 1


def test_no_then_a_new_slot_books_the_new_slot(fake_tms):
    conversation_id = start().json()["conversation_id"]
    say(conversation_id, "tomorrow morning")
    say(conversation_id, "no")
    say(conversation_id, "tomorrow afternoon")

    say(conversation_id, "yes")

    assert fake_tms.timeline == [{"date": tomorrow(), "slot": "afternoon"}]


def test_unclear_message_asks_again_and_writes_nothing(fake_tms):
    conversation_id = start().json()["conversation_id"]

    reply = say(conversation_id, "hello?")

    assert "day" in reply
    assert fake_tms.write_requests == []


def test_failed_reads_are_retried(fake_tms):
    fake_tms.fail_next_reads = 2

    assert start().status_code == 200


def test_unknown_awb_gives_404(fake_tms):
    assert start(awb="NO-SUCH-AWB").status_code == 404


def test_rejected_key_gives_401(fake_tms):
    assert start(key="wrong-key").status_code == 401


def test_unknown_conversation_gives_404(fake_tms):
    response = client.post("/api/eval/conversations/nope/messages", json={"text": "hi"})

    assert response.status_code == 404
