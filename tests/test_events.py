import json
import sqlite3

import pytest

from app import background, conversation, db, events, outbox
from app.tms import MAX_ATTEMPTS, TmsClient, tenant_of
from tests.fake_tms import GOOD_KEY
from tests.times import TOMORROW

TENANT = tenant_of(GOOD_KEY)


def kinds(ndr_id="NDR-AWB1"):
    return [event["kind"] for event in events.timeline(TENANT, ndr_id)]


def a_full_chat(fake_tms):
    conversation_id, _ = conversation.start(fake_tms.ndrs["AWB1"], GOOD_KEY)
    conversation.handle_message(conversation_id, "tomorrow evening")
    conversation.handle_message(conversation_id, "yes")
    return conversation_id


def test_a_chat_is_on_record_in_the_order_it_happened(fake_tms):
    conversation_id = a_full_chat(fake_tms)

    assert kinds() == [
        "started",
        "reply_out",  # the opening message
        "message_in",  # "tomorrow evening"
        "decided",
        "reply_out",  # the read-back
        "message_in",  # "yes"
        "step_saved",
        "step_result",
        "decided",
        "reply_out",  # "booked"
    ]
    timeline = events.timeline(TENANT, "NDR-AWB1")
    assert timeline[2]["detail"] == {"text": "tomorrow evening"}
    read_back = {"intent": "reattempt", "step": "collect", "state": "awaiting_confirmation", "language": "en", "path": "rule"}
    assert timeline[3]["detail"] == read_back
    assert timeline[6]["detail"] == {"action": "reattempt", "payload": {"date": TOMORROW, "slot": "evening"}}
    assert timeline[7]["detail"]["result"] == "done"
    assert timeline[8]["detail"] == {"intent": "yes", "step": "confirm", "state": "closed", "language": "en", "path": "rule"}
    assert timeline[0]["detail"] == {"awb": "AWB1", "reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en"}
    assert timeline[2]["conversation_id"] == conversation_id
    assert timeline[6]["conversation_id"] is None  # an outbox step belongs to the NDR, not to one chat


def test_a_lost_answer_and_the_later_resend_are_both_on_record(fake_tms):
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS
    a_full_chat(fake_tms)

    background.run_once()

    results = [event["detail"]["result"] for event in events.timeline(TENANT, "NDR-AWB1") if event["kind"] == "step_result"]
    assert results == ["no_answer", "done"]


def test_a_refusal_is_on_record_with_the_reason(fake_tms):
    tms = TmsClient("http://tms.test", GOOD_KEY, transport=fake_tms.transport())

    outbox.submit(tms, "NDR-AWB1", "AWB1", "reattempt", {"date": TOMORROW, "slot": "midnight"})

    assert events.timeline(TENANT, "NDR-AWB1")[-1]["detail"] == {
        "action": "reattempt",
        "result": "refused",
        "refusal": "BAD_SLOT",
    }


def test_each_failed_delivery_has_its_own_timeline(fake_tms):
    fake_tms.add_ndr("AWB2")
    a_full_chat(fake_tms)
    conversation.start(fake_tms.ndrs["AWB2"], GOOD_KEY)

    assert kinds("NDR-AWB2") == ["started", "reply_out"]
    assert len(kinds("NDR-AWB1")) == 10


@pytest.mark.parametrize("change", ["UPDATE events SET kind = 'something else'", "DELETE FROM events"])
def test_the_database_refuses_to_change_or_delete_an_event(fake_tms, change):
    a_full_chat(fake_tms)

    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction() as connection:
            connection.execute(change)

    assert len(kinds()) == 10


def test_the_api_key_is_never_written_into_an_event(fake_tms):
    a_full_chat(fake_tms)

    assert GOOD_KEY not in json.dumps(events.timeline(TENANT, "NDR-AWB1"))
