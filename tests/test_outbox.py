import json
import logging
import random
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import httpx2
import pytest

from app import background, config, db, outbox
from app.outbox import AlreadyResolved, idempotency_key
from app.tms import MAX_ATTEMPTS, TmsClient
from tests.fake_tms import GOOD_KEY
from tests.threads import at_the_same_moment
from tests.times import TOMORROW

EVENING = {"date": TOMORROW, "slot": "evening"}
MORNING = {"date": TOMORROW, "slot": "morning"}


@pytest.fixture
def tms(fake_tms):
    return TmsClient("http://tms.test", GOOD_KEY, transport=fake_tms.transport())


def book(tms, payload=EVENING, awb="AWB1"):
    return outbox.submit(tms, f"NDR-{awb}", awb, "reattempt", payload)


def steps():
    with db.transaction() as connection:
        return connection.execute("SELECT * FROM outbox ORDER BY id").fetchall()


def keys_on_disk():
    with db.transaction() as connection:
        return [row["api_key"] for row in connection.execute("SELECT * FROM tms_keys")]


def restart():
    """What a restart is to the outbox: nothing left in memory, then the start-up job runs."""
    outbox._being_sent.clear()
    background.run_once()


# The idempotency key


def test_the_same_change_always_gives_the_same_key():
    assert idempotency_key("t1", "NDR1", "reattempt", EVENING) == idempotency_key("t1", "NDR1", "reattempt", EVENING)


def test_the_order_of_the_payload_fields_does_not_matter():
    one = idempotency_key("t1", "NDR1", "reattempt", {"date": TOMORROW, "slot": "evening"})
    other = idempotency_key("t1", "NDR1", "reattempt", {"slot": "evening", "date": TOMORROW})

    assert one == other


@pytest.mark.parametrize(
    "changed",
    [
        ("t2", "NDR1", "reattempt", EVENING),  # another TMS account
        ("t1", "NDR2", "reattempt", EVENING),  # another failed delivery
        ("t1", "NDR1", "rto", EVENING),  # another action
        ("t1", "NDR1", "reattempt", MORNING),  # another slot
    ],
)
def test_any_change_gives_a_new_key(changed):
    assert idempotency_key(*changed) != idempotency_key("t1", "NDR1", "reattempt", EVENING)


# Saved first, then sent


def test_the_step_and_the_api_key_are_saved_before_the_tms_is_called(fake_tms):
    seen_when_the_call_arrived = []

    def watching(request):
        seen_when_the_call_arrived.append(([step["status"] for step in steps()], keys_on_disk()))
        return fake_tms.handle(request)

    tms = TmsClient("http://tms.test", GOOD_KEY, transport=httpx2.MockTransport(watching))

    book(tms)

    assert seen_when_the_call_arrived == [(["pending"], [GOOD_KEY])]


def test_a_confirmed_step_is_done_and_the_api_key_is_deleted(tms, fake_tms):
    assert book(tms) == "done"

    (step,) = steps()
    assert step["status"] == "done"
    assert step["finished_at"] is not None
    assert fake_tms.shipments["AWB1"]["next_attempt"] == EVENING
    assert keys_on_disk() == []


def test_the_same_change_asked_for_twice_is_saved_and_sent_once(tms, fake_tms):
    book(tms)

    assert book(tms) == "done"
    assert len(steps()) == 1
    assert len(fake_tms.write_keys) == 1


def test_a_refused_step_is_recorded_and_does_not_block_a_new_one(tms, fake_tms):
    assert book(tms, {"date": TOMORROW, "slot": "midnight"}) == "refused"
    assert steps()[0]["refusal"] == "BAD_SLOT"
    assert keys_on_disk() == []

    assert book(tms, EVENING) == "done"
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1


# Lost answers


def test_a_step_with_no_clear_answer_stays_pending_and_the_timer_finishes_it(tms, fake_tms):
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS  # the TMS books it, but every answer is lost

    assert book(tms) == "pending"
    assert keys_on_disk() == [GOOD_KEY]  # kept, so the step can still be finished

    background.run_once()

    assert steps()[0]["status"] == "done"
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1
    assert len(set(fake_tms.write_keys)) == 1  # every send carried the same key
    assert keys_on_disk() == []


def test_asking_again_while_pending_sends_the_same_step_again(tms, fake_tms):
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS
    book(tms)

    assert book(tms) == "done"
    assert len(steps()) == 1
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1


# The app stops at the worst moments


def test_stopping_after_the_save_and_before_the_call_loses_nothing(tms, fake_tms):
    outbox._save(tms, "NDR-AWB1", "AWB1", "reattempt", EVENING, step=1)
    assert fake_tms.write_keys == []  # the app stopped here: saved, never sent

    restart()

    assert steps()[0]["status"] == "done"
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1


def test_stopping_after_the_call_and_before_the_answer_is_recorded_books_once(tms, fake_tms):
    step = outbox._save(tms, "NDR-AWB1", "AWB1", "reattempt", EVENING, step=1)
    tms.write(step["awb"], step["action"], json.loads(step["payload"]), step["idempotency_key"])
    assert steps()[0]["status"] == "pending"  # the app stopped here: booked, not recorded

    restart()

    assert steps()[0]["status"] == "done"
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1


def test_500_bookings_with_lost_answers_and_restarts_leave_exactly_500_events(fake_tms, fake_clock):
    dice = random.Random(22)
    fake_tms.rate_limit_on = True

    for number in range(500):
        fake_clock.time += 15
        awb = f"AWB{number + 2}"
        fake_tms.add_ndr(awb)
        tms = TmsClient("http://tms.test", GOOD_KEY, transport=fake_tms.transport())
        fault = dice.choice(["none", "none", "answers lost", "all answers lost", "stop before call", "stop after call"])

        if fault == "none":
            book(tms, awb=awb)
        elif fault == "answers lost":
            fake_tms.lose_next_write_responses = dice.randint(1, MAX_ATTEMPTS - 1)
            book(tms, awb=awb)
        elif fault == "all answers lost":
            fake_tms.lose_next_write_responses = MAX_ATTEMPTS
            book(tms, awb=awb)
            restart()
        else:
            step = outbox._save(tms, f"NDR-{awb}", awb, "reattempt", EVENING, step=1)
            if fault == "stop after call":
                tms.write(awb, "reattempt", EVENING, step["idempotency_key"])
            restart()

    booked = [fake_tms.events(f"AWB{number + 2}", "REATTEMPT_SCHEDULED") for number in range(500)]
    assert booked == [1] * 500
    assert [step["status"] for step in steps()] == ["done"] * 500
    assert keys_on_disk() == []


# One resolution per failed delivery


def test_a_different_change_for_the_same_ndr_is_blocked_once_one_is_done(tms, fake_tms):
    book(tms, EVENING)

    with pytest.raises(AlreadyResolved):
        book(tms, MORNING)

    assert len(fake_tms.write_keys) == 1  # the second change never reached the TMS
    assert fake_tms.shipments["AWB1"]["next_attempt"] == EVENING


def test_a_different_change_is_blocked_while_the_first_is_still_pending(tms, fake_tms):
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS
    book(tms, EVENING)

    with pytest.raises(AlreadyResolved):
        book(tms, MORNING)


def test_the_database_itself_refuses_a_second_live_step():
    insert = (
        "INSERT INTO outbox (tenant, ndr_id, awb, step, action, payload, idempotency_key, created_at)"
        " VALUES ('t1', 'NDR1', 'AWB1', 1, 'reattempt', '{}', ?, '2026-12-22T00:00:00+00:00')"
    )
    with db.transaction() as connection:
        connection.execute(insert, ("key-1",))

    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction() as connection:
            connection.execute(insert, ("key-2",))


def test_another_ndr_and_another_account_are_not_blocked(tms, fake_tms):
    fake_tms.add_ndr("AWB2")
    other_account = TmsClient("http://tms.test", "another-key", transport=fake_tms.transport())
    book(tms, EVENING)

    assert book(tms, MORNING, awb="AWB2") == "done"
    outbox._save(other_account, "NDR-AWB1", "AWB1", "reattempt", MORNING, step=1)  # saved without complaint

    assert len(steps()) == 3


# Many at the same moment


def new_client(fake_tms):
    return TmsClient("http://tms.test", GOOD_KEY, transport=fake_tms.transport())


def test_twenty_bookings_at_the_same_moment_all_go_through(fake_tms):
    awbs = [f"AWB{number}" for number in range(2, 22)]
    for awb in awbs:
        fake_tms.add_ndr(awb)

    results = at_the_same_moment([lambda awb=awb: book(new_client(fake_tms), awb=awb) for awb in awbs])

    assert results == ["done"] * 20
    assert [fake_tms.events(awb, "REATTEMPT_SCHEDULED") for awb in awbs] == [1] * 20


def test_the_same_change_from_ten_threads_at_the_same_moment_books_once(fake_tms):
    results = at_the_same_moment([lambda: book(new_client(fake_tms)) for _ in range(10)])

    assert set(results) <= {"done", "pending"}  # pending: another thread was sending it at that instant
    assert len(steps()) == 1
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1


def test_different_changes_at_the_same_moment_let_only_one_through(fake_tms):
    slots = ["morning", "afternoon", "evening"] * 3

    results = at_the_same_moment(
        [lambda slot=slot: book(new_client(fake_tms), {"date": TOMORROW, "slot": slot}) for slot in slots]
    )

    assert sum(isinstance(result, AlreadyResolved) for result in results) == 6  # the two losing slots
    assert len(steps()) == 1
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1


# One sender at a time, and giving up


def test_a_step_that_is_being_sent_is_not_sent_by_a_second_thread(tms, fake_tms):
    step = outbox._save(tms, "NDR-AWB1", "AWB1", "reattempt", EVENING, step=1)
    outbox._being_sent.add(step["id"])  # as if another thread were in the middle of sending it

    assert outbox.send(step, tms) == "pending"
    assert fake_tms.write_keys == []


def test_after_48_hours_a_pending_step_is_given_up_and_its_api_key_deleted(tms, fake_tms):
    step = outbox._save(tms, "NDR-AWB1", "AWB1", "reattempt", EVENING, step=1)
    two_days_later = datetime.fromisoformat(step["created_at"]) + timedelta(hours=49)

    outbox.send_pending(lambda api_key: tms, now=two_days_later)

    assert steps()[0]["status"] == "gave_up"
    assert fake_tms.write_keys == []
    assert keys_on_disk() == []
    with pytest.raises(AlreadyResolved):  # it may have been booked, so the NDR stays closed to new changes
        book(TmsClient("http://tms.test", GOOD_KEY, transport=fake_tms.transport()), MORNING)


# The API key


def bytes_on_disk() -> bytes:
    folder = Path(config.DATABASE_PATH).parent
    return b"".join(file.read_bytes() for file in folder.iterdir())


def test_the_api_key_is_in_the_database_files_only_while_a_step_is_pending(tms, fake_tms):
    # Something else has the database open the whole time, as a page that reads
    # it would. That keeps the write-ahead log file from being cleared on its own.
    reader = sqlite3.connect(config.DATABASE_PATH)
    reader.execute("SELECT count(*) FROM outbox").fetchall()
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS
    book(tms)
    assert GOOD_KEY.encode() in bytes_on_disk()

    outbox.send_pending(lambda api_key: tms)
    assert steps()[0]["status"] == "done"
    assert keys_on_disk() == []  # the row is deleted ...
    assert GOOD_KEY.encode() in bytes_on_disk()  # ... but an old copy is still in the log file

    db.empty_the_log()

    assert GOOD_KEY.encode() not in bytes_on_disk()
    reader.close()


def test_the_timer_job_leaves_no_copy_of_a_finished_api_key_on_disk(tms, fake_tms):
    reader = sqlite3.connect(config.DATABASE_PATH)
    reader.execute("SELECT count(*) FROM outbox").fetchall()
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS
    book(tms)

    background.run_once()

    assert steps()[0]["status"] == "done"
    assert GOOD_KEY.encode() not in bytes_on_disk()
    reader.close()


def test_a_failed_background_run_does_not_stop_the_loop_or_log_the_api_key(tms, fake_tms, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS
    book(tms)
    monkeypatch.setattr(outbox, "send", lambda step, tms: 1 / 0)
    background._stop.set()  # so the loop makes one run and then returns

    background._run_until_stopped()

    assert "background run failed" in caplog.text
    assert GOOD_KEY not in caplog.text
