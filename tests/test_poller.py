"""The timer opens chats by itself, from the TMS's own list of failed deliveries.

    which deliveries   a brand in the pilot, on the courier's own TMS account
    one chat each      one per failed attempt, also after a restart and when two passes overlap
    paging             one page a pass, the next page on the next pass, round and round
    faults             whatever the TMS does, the timer's other jobs carry on
    the log            no key, and nothing about a customer

The chat itself is opened by the same call the eval endpoint makes, so the
rules of a conversation are tested where they always were.

The timer's work is run by hand here, one round at a time.
"""

import json
import logging
import runpy
import threading
from datetime import datetime, timedelta, timezone

import httpx2
import pytest
from fastapi.testclient import TestClient

from app import background, config, conversation, db, desk, keys, limiter, outbox, poller, replies, tms
from app.conversation import handle_message
from app.language import LANGUAGES
from app.main import app
from app.tms import MAX_ATTEMPTS, tenant_of
from tests.fake_tms import GOOD_KEY
from tests.threads import at_the_same_moment

TENANT = tenant_of(GOOD_KEY)
PAGE_SIZE = 50  # the most deliveries the TMS puts on one page


@pytest.fixture(autouse=True)
def pilot(monkeypatch, fake_tms, empty_database):
    """The courier's own TMS key is set and Wakefit is in the pilot. The TMS lists one failed Wakefit delivery, AWB1."""
    monkeypatch.setattr(config, "TMS_API_KEY", GOOD_KEY)
    monkeypatch.setattr(config, "PILOT_BRANDS", ["Wakefit"])
    return fake_tms


class Wall:
    """The time the database stamps on its rows, moved by hand. It starts at the real time and only goes forward."""

    def __init__(self):
        self.now = datetime.now(timezone.utc)

    def forward(self, minutes: float) -> None:
        self.now += timedelta(minutes=minutes)


@pytest.fixture
def wall(monkeypatch):
    pretend = Wall()
    monkeypatch.setattr(db, "now", lambda: pretend.now.isoformat())
    return pretend


@pytest.fixture
def later(wall):
    """Let that many minutes pass, then run the timer's work once."""

    def later(minutes: float = 0):
        wall.forward(minutes)
        background.run_once(now=wall.now)

    return later


def rounds(count: int) -> None:
    for _ in range(count):
        background.run_once()


def chats(awb: str | None = None) -> list[dict]:
    """Every chat in the database, oldest first. With an AWB, only that delivery's."""
    with db.transaction() as connection:
        rows = connection.execute("SELECT * FROM conversations ORDER BY created_at, rowid").fetchall()
    return [dict(row) for row in rows if awb in (None, row["awb"])]


def history(chat: str) -> list[tuple[str, dict]]:
    with db.transaction() as connection:
        rows = connection.execute("SELECT kind, detail FROM events WHERE conversation_id = ? ORDER BY id", (chat,))
        return [(row["kind"], json.loads(row["detail"])) for row in rows]


def sent(chat: str, kind: str = "reply_out") -> list[str]:
    return [detail["text"] for event, detail in history(chat) if event == kind]


def say(chat: str, text: str) -> str:
    return handle_message(chat, text)[0]


def add_deliveries(fake_tms, count: int, brand: str = "Wakefit") -> None:
    """That many more failed deliveries on the TMS's list, after the ones already there."""
    first = len(fake_tms.ndrs) + 1
    for number in range(first, first + count):
        fake_tms.add_ndr(f"AWB{number}", brand=brand)


def fails_again(fake_tms, awb: str) -> dict:
    """The same shipment fails a second time. The TMS lists that as a new record with its own id."""
    again = {**fake_tms.ndrs[awb], "ndr_id": f"NDR-{awb}-2", "attempt_no": 2, "status": "open"}
    fake_tms.ndrs[f"{awb}, second attempt"] = again
    return again


def the_list_is(monkeypatch, *answers) -> list[int]:
    """The TMS answers a read of the list with these, in turn, and with the last one from then on. Returns the pages asked for."""
    left, asked = list(answers), []

    def list_ndrs(self, page, status="open"):
        asked.append(page)
        return left.pop(0) if len(left) > 1 else left[0]

    monkeypatch.setattr(tms.TmsClient, "list_ndrs", list_ndrs)
    return asked


def a_delivery(number: int, **changes) -> dict:
    record = {"ndr_id": f"NDR-{number}", "awb": f"AWB-{number}", "brand": "Wakefit", "customer": {"name": "Asha"}}
    return {**record, **changes}


def tms_played_by(monkeypatch, handler) -> None:
    """Every TMS client the app makes from now on talks to this function and not to the pretend TMS."""
    played = lambda key: tms.TmsClient("http://tms.test", key, transport=httpx2.MockTransport(handler))
    monkeypatch.setattr(tms, "client_for", played)


# A failed delivery gets a chat without anyone asking


def test_a_failed_delivery_of_a_pilot_brand_gets_a_chat_by_itself(pilot):
    background.run_once()

    [chat] = chats()
    assert (chat["tenant"], chat["ndr_id"], chat["awb"], chat["state"]) == (TENANT, "NDR-AWB1", "AWB1", "open")
    assert [kind for kind, _ in history(chat["id"])] == ["started", "reply_out"]


def test_the_chat_is_the_same_as_one_the_eval_endpoint_opens(pilot):
    background.run_once()
    pilot.add_ndr("AWB2")
    answer = TestClient(app).post("/api/eval/conversations", json={"awb": "AWB2", "tms_api_key": GOOD_KEY})
    [by_the_timer], [by_the_endpoint] = chats("AWB1"), chats("AWB2")
    assert answer.json()["conversation_id"] == by_the_endpoint["id"]

    def what_matters(chat):
        apart = ("id", "ndr_id", "awb", "created_at", "updated_at")
        row = {name: value for name, value in chat.items() if name not in apart}
        events = [(kind, {**detail, "awb": None}) for kind, detail in history(chat["id"])]
        return row, events

    assert what_matters(by_the_timer) == what_matters(by_the_endpoint)
    assert sent(by_the_timer["id"]) == [message["text"] for message in answer.json()["messages"]]


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_first_message_is_in_the_language_on_the_order(pilot, language):
    pilot.ndrs.clear()
    order = pilot.add_ndr("AWB7", language=language, reason_code="ADDRESS_ISSUE")

    background.run_once()

    [chat] = chats()
    assert chat["language"] == language
    assert sent(chat["id"]) == [replies.opener(language, "ADDRESS_ISSUE", "Asha", "Wakefit", order["items"][0]["name"])]


def test_the_chat_is_in_the_consoles_list():
    background.run_once()

    listed, total = desk.chats(TENANT)
    assert total == 1 and listed[0]["awb"] == "AWB1"


def test_a_customer_can_be_rescued_in_a_chat_the_timer_opened(pilot):
    background.run_once()
    [chat] = chats()

    say(chat["id"], "tomorrow evening")
    say(chat["id"], "yes")

    assert pilot.events("AWB1", "REATTEMPT_SCHEDULED") == 1
    assert chats()[0]["state"] == "closed"


def test_the_servers_key_is_stored_with_the_chat_so_a_yes_can_be_sent_after_a_restart():
    assert keys.get(TENANT) is None

    background.run_once()

    assert keys.get(TENANT) == GOOD_KEY


def test_the_reminder_comes_after_the_usual_wait_however_often_the_list_is_read_meanwhile(later, monkeypatch):
    monkeypatch.setattr(config, "REMINDER_AFTER_MINUTES", 30)
    later()
    [chat] = chats()

    for _ in range(4):
        later(minutes=7)  # 28 minutes, and the page with this delivery on it read four more times
    assert sent(chat["id"], "reminder") == []

    later(minutes=3)
    assert len(sent(chat["id"], "reminder")) == 1


def test_a_pass_writes_nothing_to_the_tms_and_leaves_no_connection_open(pilot):
    rounds(3)

    assert pilot.calls == [("GET", "/v1/ndr")] * 3
    assert len(pilot.clients) == 3 and all(client._http.is_closed for client in pilot.clients)


# One chat for each failed attempt


def test_reading_the_same_page_again_opens_nothing_new_and_leaves_the_chat_as_it_was():
    background.run_once()
    before = chats()

    rounds(5)

    assert chats() == before


def test_a_restart_opens_no_second_chat_and_the_round_starts_over(pilot, monkeypatch):
    add_deliveries(pilot, 2 * PAGE_SIZE)  # three pages
    rounds(2)
    assert len(chats()) == 2 * PAGE_SIZE

    monkeypatch.setattr(poller, "_next_page", 1)  # what a restart does to the poller
    rounds(3)

    assert pilot.pages_read == [1, 2, 1, 2, 3]
    assert sorted(chat["awb"] for chat in chats()) == sorted(pilot.ndrs)


def test_passes_that_run_at_the_same_moment_open_one_chat_each(pilot):
    add_deliveries(pilot, 5)

    at_the_same_moment([background.run_once] * 4)

    assert sorted(chat["awb"] for chat in chats()) == sorted(pilot.ndrs)


def test_a_pass_that_starts_while_another_is_still_reading_does_nothing(pilot, monkeypatch):
    reading, may_answer, reads = threading.Event(), threading.Event(), []

    def held_up(request):
        reads.append(request.url.path)
        if len(reads) == 1:
            reading.set()
            may_answer.wait(5)
        return pilot.handle(request)

    tms_played_by(monkeypatch, held_up)
    first = threading.Thread(target=poller.open_missing_chats)
    first.start()
    assert reading.wait(5)

    poller.open_missing_chats()  # the second pass, while the first waits for the TMS

    assert len(reads) == 1
    may_answer.set()
    first.join(5)
    assert len(chats()) == 1

    poller.open_missing_chats()  # and once the first is over, the next pass runs as usual
    assert len(reads) == 2


def unanswered(chat):
    pass


def answered(chat):
    say(chat, "tomorrow evening")


def resolved(chat):
    say(chat, "I want to pay online")
    assert say(chat, "yes").startswith("Done.")  # the TMS still lists the delivery as open after this


def taken_over(chat):
    conversation.take_over(chat, TENANT, "desk@dellivery.example")


def stopped(chat):
    say(chat, "STOP")


@pytest.mark.parametrize("bring_the_chat_to", [unanswered, answered, resolved, taken_over, stopped])
def test_a_delivery_that_has_a_chat_gets_no_second_one_whatever_has_happened_in_it(pilot, bring_the_chat_to):
    chat, _ = conversation.start(pilot.ndrs["AWB1"], GOOD_KEY)  # opened by something else, not by the timer
    bring_the_chat_to(chat)
    before = chats()

    rounds(3)

    assert chats() == before


def test_a_delivery_that_fails_a_second_time_gets_a_chat_for_that_attempt(pilot):
    background.run_once()
    fails_again(pilot, "AWB1")

    rounds(3)

    assert [chat["ndr_id"] for chat in chats("AWB1")] == ["NDR-AWB1", "NDR-AWB1-2"]


def test_a_customer_who_said_stop_is_not_written_to_about_a_later_attempt(pilot):
    background.run_once()
    say(chats()[0]["id"], "STOP")
    fails_again(pilot, "AWB1")

    rounds(3)

    assert [(chat["ndr_id"], chat["state"]) for chat in chats()] == [("NDR-AWB1", "opted_out")]


def test_a_stop_on_one_delivery_does_not_silence_another(pilot):
    pilot.add_ndr("AWB2")
    stopped(conversation.start(pilot.ndrs["AWB2"], GOOD_KEY)[0])

    background.run_once()

    assert [chat["awb"] for chat in chats() if chat["state"] == "open"] == ["AWB1"]


@pytest.mark.parametrize("bring_the_chat_to", [unanswered, stopped])
def test_a_chat_in_another_tms_account_does_not_count(pilot, bring_the_chat_to):
    theirs, _ = conversation.start(pilot.ndrs["AWB1"], "another-accounts-key")
    bring_the_chat_to(theirs)

    background.run_once()

    assert [chat["tenant"] for chat in chats("AWB1")] == [tenant_of("another-accounts-key"), TENANT]


# Which deliveries


def test_a_brand_outside_the_pilot_gets_no_chat(pilot):
    pilot.add_ndr("AWB2", brand="Juniper")

    rounds(2)

    assert [chat["awb"] for chat in chats()] == ["AWB1"]


def test_every_brand_named_is_in_the_pilot_whatever_capitals_and_spaces_the_tms_writes_it_with(pilot, monkeypatch):
    monkeypatch.setattr(config, "PILOT_BRANDS", ["wakefit", "The Corner Store"])
    pilot.add_ndr("AWB2", brand="  the corner STORE ")
    pilot.add_ndr("AWB3", brand="The Corner")
    pilot.add_ndr("AWB4", brand="Wakefit Home")

    background.run_once()

    assert [chat["awb"] for chat in chats()] == ["AWB1", "AWB2"]


def test_a_delivery_the_tms_no_longer_lists_as_open_gets_no_chat(pilot):
    pilot.add_ndr("AWB2")["status"] = "closed"

    rounds(2)

    assert [chat["awb"] for chat in chats()] == ["AWB1"]


def test_with_no_pilot_brand_the_list_is_not_even_read(pilot, monkeypatch):
    monkeypatch.setattr(config, "PILOT_BRANDS", [])

    rounds(3)

    assert pilot.calls == [] and pilot.clients == [] and chats() == []


def test_without_the_couriers_own_key_the_list_is_not_even_read(pilot, monkeypatch):
    monkeypatch.setattr(config, "TMS_API_KEY", "")

    rounds(3)

    assert pilot.calls == [] and pilot.clients == [] and chats() == []


@pytest.mark.parametrize(
    "setting, brands",
    [
        (None, []),
        ("", []),
        (" , ,", []),
        ("Wakefit", ["Wakefit"]),
        (" Wakefit , The Corner Store,Loom,", ["Wakefit", "The Corner Store", "Loom"]),
    ],
)
def test_no_brand_is_in_the_pilot_unless_the_setting_names_it(monkeypatch, setting, brands):
    # The settings as app/config.py would read them from this environment. The app's own settings are not touched.
    monkeypatch.delenv("PILOT_BRANDS", raising=False)
    if setting is not None:
        monkeypatch.setenv("PILOT_BRANDS", setting)

    assert runpy.run_path(config.__file__)["PILOT_BRANDS"] == brands


# Paging


def test_each_pass_reads_one_page_and_the_next_pass_reads_the_next(pilot):
    add_deliveries(pilot, 2 * PAGE_SIZE + 9)  # 110 in all: three pages

    background.run_once()
    assert (pilot.pages_read, len(pilot.calls), len(chats())) == ([1], 1, PAGE_SIZE)

    background.run_once()
    assert (pilot.pages_read, len(pilot.calls), len(chats())) == ([1, 2], 2, 2 * PAGE_SIZE)

    background.run_once()
    assert (pilot.pages_read, len(pilot.calls), len(chats())) == ([1, 2, 3], 3, 110)
    assert sorted(chat["awb"] for chat in chats()) == sorted(pilot.ndrs)


def test_after_the_last_page_it_starts_again_from_the_first(pilot):
    add_deliveries(pilot, PAGE_SIZE)  # two pages

    rounds(5)

    assert pilot.pages_read == [1, 2, 1, 2, 1]
    assert len(chats()) == PAGE_SIZE + 1


def test_a_delivery_that_fails_later_is_found_on_a_later_round(pilot):
    add_deliveries(pilot, PAGE_SIZE)
    rounds(2)

    pilot.add_ndr("AWB-LATE")
    rounds(2)

    assert len(chats("AWB-LATE")) == 1 and len(chats()) == PAGE_SIZE + 2


@pytest.mark.parametrize("next_page", [None, "2", 0, -3, True, 2.0, [2], {"page": 2}, 1])
def test_a_next_page_that_makes_no_sense_sends_it_back_to_the_first(monkeypatch, next_page):
    asked = the_list_is(monkeypatch, {"data": [a_delivery(1)], "next_page": next_page})

    rounds(3)

    assert asked == [1, 1, 1] and len(chats()) == 1


def test_a_next_page_that_does_not_move_forward_sends_it_back_to_the_first(monkeypatch):
    first, second, stuck = ({"data": [], "next_page": page} for page in (2, 3, 3))
    asked = the_list_is(monkeypatch, first, second, stuck, first)

    rounds(4)

    assert asked == [1, 2, 3, 1]


def test_a_page_with_more_deliveries_than_one_pass_may_open_is_finished_by_the_passes_after_it(monkeypatch):
    most = poller.MOST_CHATS_IN_ONE_PASS
    assert most == PAGE_SIZE  # a page of the size the TMS really sends is always finished in one pass
    oversized = {"data": [a_delivery(number) for number in range(2 * most + 20)], "next_page": 2}
    asked = the_list_is(monkeypatch, oversized, oversized, oversized, {"data": [], "next_page": None})

    opened = []
    for _ in range(4):
        background.run_once()
        opened.append(len(chats()))

    assert opened == [most, 2 * most, 2 * most + 20, 2 * most + 20]
    assert asked == [1, 1, 1, 2]


def test_a_page_is_finished_when_the_last_delivery_that_needs_a_chat_is_the_most_a_pass_may_open(monkeypatch):
    most = poller.MOST_CHATS_IN_ONE_PASS
    need_a_chat = [a_delivery(number) for number in range(most)]
    need_none = [a_delivery(most + number, brand="Juniper") for number in range(5)]
    asked = the_list_is(monkeypatch, {"data": need_a_chat + need_none, "next_page": 2}, {"data": [], "next_page": None})

    rounds(2)

    assert asked == [1, 2] and len(chats()) == most


def test_a_full_page_that_is_all_opened_in_one_pass_is_not_read_twice(pilot):
    add_deliveries(pilot, poller.MOST_CHATS_IN_ONE_PASS)  # the first page is full, and one more is on the second

    rounds(2)

    assert pilot.pages_read == [1, 2] and len(chats()) == poller.MOST_CHATS_IN_ONE_PASS + 1


# Whatever the TMS does


def test_a_read_that_fails_is_tried_again_in_the_same_pass(pilot):
    pilot.fail_next_reads = 2

    background.run_once()

    assert len(pilot.calls) == 3 and len(chats()) == 1


def test_when_the_tms_gives_no_answer_the_pass_ends_and_the_same_page_is_read_next_time(pilot):
    add_deliveries(pilot, PAGE_SIZE)
    background.run_once()
    pilot.fail_next_reads = MAX_ATTEMPTS

    background.run_once()  # page 2 cannot be read
    assert len(chats()) == PAGE_SIZE

    background.run_once()
    assert pilot.pages_read == [1, 2] and len(chats()) == PAGE_SIZE + 1


def test_a_pass_gives_up_on_a_slow_tms_after_its_own_short_time(fake_clock, monkeypatch):
    tries = []

    def never_answers(request):
        tries.append(request.url.path)
        fake_clock.time += request.extensions["timeout"]["read"]  # each try waits as long as it is allowed to
        raise httpx2.ReadTimeout("no answer", request=request)

    tms_played_by(monkeypatch, never_answers)
    started = fake_clock.now()

    background.run_once()

    assert tries and chats() == []
    assert fake_clock.now() - started <= poller.SECONDS_FOR_ONE_PASS + 1
    assert poller.SECONDS_FOR_ONE_PASS < background.SECONDS_BETWEEN_RUNS < config.TMS_CALL_BUDGET_SECONDS


def test_a_rate_limit_ends_the_pass_without_waiting_it_out(pilot, fake_clock):
    pilot.rate_limit_on = True
    pilot.use_up_this_minute()  # someone else has used the key's 30 calls
    started = fake_clock.now()

    background.run_once()
    assert (len(pilot.calls), chats(), fake_clock.now() - started) == (1, [], 0)

    fake_clock.time += 30
    background.run_once()  # the TMS said to stay quiet for a minute, so nothing is even sent
    assert (len(pilot.calls), chats()) == (1, [])

    fake_clock.time += 31
    background.run_once()
    assert len(pilot.calls) == 2 and len(chats()) == 1


def test_the_list_waits_while_customers_are_using_more_than_its_share_of_the_calls(pilot, fake_clock):
    client = tms.client_for(GOOD_KEY)
    for _ in range(limiter.BACKGROUND_CALLS_PER_MINUTE):
        client.check_pincode("400021")  # calls made for customers who are waiting for a reply

    background.run_once()
    assert pilot.pages_read == [] and chats() == []

    assert client.check_pincode("400021")["serviceable"]  # a customer's call still goes out at once
    fake_clock.time += 61
    background.run_once()
    assert pilot.pages_read == [1] and len(chats()) == 1


def test_one_call_short_of_its_share_the_list_is_read(pilot):
    client = tms.client_for(GOOD_KEY)
    for _ in range(limiter.BACKGROUND_CALLS_PER_MINUTE - 1):
        client.check_pincode("400021")

    background.run_once()

    assert pilot.pages_read == [1]


def test_a_key_the_tms_refuses_opens_nothing_and_breaks_nothing(pilot, monkeypatch):
    monkeypatch.setattr(config, "TMS_API_KEY", "a-key-the-tms-does-not-know")

    rounds(2)

    assert pilot.calls == [("GET", "/v1/ndr")] * 2 and chats() == []


def test_a_refusal_sends_it_back_to_the_first_page(pilot, monkeypatch):
    add_deliveries(pilot, PAGE_SIZE)
    background.run_once()
    monkeypatch.setattr(config, "TMS_API_KEY", "a-key-the-tms-does-not-know")
    background.run_once()  # page 2 is refused

    monkeypatch.setattr(config, "TMS_API_KEY", GOOD_KEY)
    rounds(2)

    assert pilot.pages_read == [1, 1, 2] and len(chats()) == PAGE_SIZE + 1


@pytest.mark.parametrize("data", [None, "AWB1", {"awb": "AWB1"}, 7, True])
def test_an_answer_that_holds_no_list_of_deliveries_opens_nothing_and_the_round_goes_on(monkeypatch, production_logs, data):
    asked = the_list_is(monkeypatch, {"data": data, "next_page": 2}, {"next_page": 3}, {})

    rounds(4)

    assert chats() == [] and asked == [1, 2, 3, 1]
    assert production_logs.getvalue() == ""


def test_rows_that_are_not_deliveries_are_skipped_and_the_rest_get_their_chats(monkeypatch, production_logs):
    rows = [
        None,
        "AWB-1",
        7,
        [],
        {},
        a_delivery(1, ndr_id=None),
        a_delivery(2, awb=""),
        a_delivery(3, brand=None),
        a_delivery(4, brand=["Wakefit"]),
        a_delivery(5, customer="nobody", address=7, items="none"),
        a_delivery(6),
    ]
    the_list_is(monkeypatch, {"data": rows, "next_page": None})

    background.run_once()

    assert [chat["awb"] for chat in chats()] == ["AWB-5", "AWB-6"]
    # Skipped quietly: a row like these is no error of ours, and it would be logged again on every round.
    assert production_logs.getvalue().count("\n") == 1 and "failed deliveries: 2" in production_logs.getvalue()


def test_an_id_written_with_spaces_or_as_a_number_still_gets_one_chat(monkeypatch):
    rows = [a_delivery(1, ndr_id=" NDR-1 ", awb=" AWB-1 "), a_delivery(2, ndr_id=2002, awb=3003)]
    the_list_is(monkeypatch, {"data": rows, "next_page": None})
    background.run_once()
    before = chats()

    rounds(3)

    assert chats() == before  # found again under the same ids, so neither chat is opened or touched a second time
    assert [(chat["ndr_id"], chat["awb"]) for chat in before] == [("NDR-1", "AWB-1"), ("2002", "3003")]


def test_one_delivery_that_cannot_be_opened_does_not_stop_the_others(pilot, monkeypatch):
    add_deliveries(pilot, 2)
    real = conversation.start

    def breaks_for_the_second(ndr, api_key):
        if ndr["awb"] == "AWB2":
            raise RuntimeError("this order cannot be opened")
        return real(ndr, api_key)

    monkeypatch.setattr(conversation, "start", breaks_for_the_second)
    background.run_once()
    assert [chat["awb"] for chat in chats()] == ["AWB1", "AWB3"]

    monkeypatch.setattr(conversation, "start", real)
    background.run_once()  # and it is tried again the next time its page is read
    assert [chat["awb"] for chat in chats()] == ["AWB1", "AWB3", "AWB2"]


def breaks(*args, **kwargs):
    raise RuntimeError("something broke")


PARTS_OF_A_PASS = [
    (tms, "client_for"),
    (tms.TmsClient, "list_ndrs"),
    (poller, "_needs_a_chat"),
    (conversation, "start"),
    (poller, "_page_after"),
]


@pytest.mark.parametrize("broken", PARTS_OF_A_PASS)
def test_whatever_breaks_while_looking_for_new_deliveries_the_timers_other_jobs_still_run(monkeypatch, broken):
    done = []
    monkeypatch.setattr(db, "empty_the_log", lambda: done.append("the log file"))
    monkeypatch.setattr(*broken, breaks)

    background.run_once()

    assert done == ["the log file"]
    poller.open_missing_chats()  # and it never raises


def test_when_the_list_cannot_be_read_a_reminder_that_is_due_still_goes_out(pilot, later, monkeypatch):
    monkeypatch.setattr(config, "REMINDER_AFTER_MINUTES", 30)
    later()
    [chat] = chats()
    pilot.fail_next_reads = 1000

    later(minutes=31)

    assert len(sent(chat["id"], "reminder")) == 1


def test_new_deliveries_are_looked_for_after_the_customers_who_are_already_waiting(monkeypatch):
    order = []
    monkeypatch.setattr(outbox, "send_pending", lambda *args: order.append("the outbox"))
    monkeypatch.setattr(conversation, "follow_up", lambda *args: order.append("follow up"))
    monkeypatch.setattr(poller, "open_missing_chats", lambda: order.append("new deliveries"))
    monkeypatch.setattr(keys, "forget_unneeded", lambda *args: order.append("stored keys"))
    monkeypatch.setattr(db, "empty_the_log", lambda: order.append("the log file"))

    background.run_once()

    assert order == ["the outbox", "follow up", "new deliveries", "stored keys", "the log file"]


# The log


def test_neither_the_key_nor_anything_about_a_customer_is_in_a_log_line(pilot, monkeypatch, production_logs, caplog):
    caplog.set_level(logging.DEBUG)
    wrong_key = "a-key-the-tms-does-not-know"
    pilot.add_ndr("AWB2", name="Ravi Kumar")

    pilot.fail_next_reads = MAX_ATTEMPTS
    background.run_once()  # no answer from the TMS

    monkeypatch.setattr(config, "TMS_API_KEY", wrong_key)
    background.run_once()  # a refusal
    monkeypatch.setattr(config, "TMS_API_KEY", GOOD_KEY)

    def breaks_with_details(ndr, api_key):
        raise RuntimeError(f"no chat for {ndr['customer']['name']} at {ndr['address']['line1']} with {api_key}")

    with monkeypatch.context() as broken:
        broken.setattr(conversation, "start", breaks_with_details)
        background.run_once()  # deliveries that cannot be opened
    with monkeypatch.context() as broken:
        broken.setattr(poller, "_needs_a_chat", lambda ndr: breaks_with_details(ndr, GOOD_KEY))
        background.run_once()  # an error nobody planned for
    background.run_once()  # and a pass that works

    logged = production_logs.getvalue()
    for line in (
        "the list of failed deliveries could not be read this time",
        "the TMS refused to give the list of failed deliveries: 401",
        "a chat could not be opened for a failed delivery: RuntimeError",
        "looking for new failed deliveries failed: RuntimeError",
        "chats opened from page 1 of the failed deliveries: 2",
    ):
        assert line in logged
    assert logged.count("chats opened from page") == 1  # a chat that could not be opened is not counted as opened
    everything = logged + caplog.text
    for secret in (GOOD_KEY, wrong_key, "Asha", "Ravi", "Kumar", "Lake Road", "9000000000"):
        assert secret not in everything


def test_a_pass_that_opens_nothing_logs_nothing(production_logs):
    background.run_once()
    logged_once = production_logs.getvalue()

    rounds(3)

    assert production_logs.getvalue() == logged_once
