"""The operations console: who gets in, what they see, and what taking a chat over does.

    sign-in       one desk account, from the settings. A stranger sees the sign-in page and nothing else
    the list      the chats of the console's own TMS account, with a status filter and a reason filter
    the numbers   contacted, resolved, rescued and time to resolve
    one chat      the conversation, and the timeline of its delivery
    takeover      a person takes the chat, and the assistant is silent in it until it is handed back
"""

import json
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import background, config, conversation, db, desk, events, replies, sessions
from app.conversation import handle_message
from app.main import app
from app.tms import MAX_ATTEMPTS, tenant_of
from tests.fake_tms import GOOD_KEY
from tests.threads import at_the_same_moment

EMAIL, PASSWORD = "desk@dellivery.example", "only-for-these-tests"
TENANT = tenant_of(GOOD_KEY)
ANOTHER_ACCOUNT = "the-key-of-another-tms-account"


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


@pytest.fixture(autouse=True)
def console_settings(monkeypatch):
    """The console shows the pretend TMS's account, and has one desk account."""
    monkeypatch.setattr(config, "TMS_API_KEY", GOOD_KEY)
    monkeypatch.setattr(config, "CONSOLE_EMAIL", EMAIL)
    monkeypatch.setattr(config, "CONSOLE_PASSWORD", PASSWORD)
    monkeypatch.setattr(config, "DEMO_SIGN_IN", False)


@pytest.fixture
def stranger():
    """A browser that has not signed in."""
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def browser():
    """A browser that has signed in to the console."""
    browser = TestClient(app, follow_redirects=False)
    assert browser.post("/sign-in", data={"email": EMAIL, "password": PASSWORD}).status_code == 303
    return browser


@pytest.fixture
def timer(wall):
    """One round of the timer's work, at the time on the wall."""
    return lambda: background.run_once(now=wall.now)


@pytest.fixture
def chat(fake_tms):
    """A new conversation about the failed delivery AWB1. The customer has said nothing yet."""
    return new_chat(fake_tms, "AWB1")


@pytest.fixture
def taken(chat):
    """That conversation, taken over by the person at the desk."""
    assert conversation.take_over(chat, TENANT, EMAIL) == "done"
    return chat


def new_chat(fake_tms, awb, key=GOOD_KEY, **order):
    ndr = fake_tms.ndrs.get(awb) or fake_tms.add_ndr(awb, **order)
    return conversation.start(ndr, key)[0]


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


def english(situation, **blanks):
    return replies.say("en", situation, **blanks)


def page_of(browser, chat):
    return browser.get(f"/console/chats/{chat}").text


def promise(chat, fake_tms):
    """The customer says yes to "tomorrow evening", the TMS's answer is lost, and they are told "we will confirm"."""
    say(chat, "tomorrow evening")
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS
    assert say(chat, "yes") == english("not_confirmed_yet")


# Sign-in


def test_the_front_door_sends_a_stranger_to_the_sign_in_page(stranger):
    response = stranger.get("/")

    assert (response.status_code, response.headers["location"]) == (303, "/sign-in")
    assert "Sign in" in stranger.get("/sign-in").text


def test_the_front_door_sends_someone_who_is_signed_in_to_the_console(browser):
    response = browser.get("/")

    assert (response.status_code, response.headers["location"]) == (303, "/console")


@pytest.mark.parametrize(
    "method, path",
    [
        ("GET", "/console"),
        ("GET", "/console/chats/CHAT"),
        ("POST", "/console/chats/CHAT/take-over"),
        ("POST", "/console/chats/CHAT/hand-back"),
        ("POST", "/console/chats/CHAT/reply"),
    ],
)
def test_every_console_address_sends_a_stranger_to_the_sign_in_page_and_does_nothing(stranger, chat, method, path):
    response = stranger.request(method, path.replace("CHAT", chat), data={"text": "hello"})

    assert (response.status_code, response.headers["location"]) == (303, "/sign-in")
    assert "AWB1" not in response.text
    assert kinds(chat) == ["started", "reply_out"]


def test_the_right_email_and_password_open_the_console(stranger):
    response = stranger.post("/sign-in", data={"email": EMAIL, "password": PASSWORD})

    assert (response.status_code, response.headers["location"]) == (303, "/console")
    assert stranger.get("/console").status_code == 200


def test_the_email_may_be_typed_in_capitals(stranger):
    assert stranger.post("/sign-in", data={"email": f" {EMAIL.upper()} ", "password": PASSWORD}).status_code == 303


@pytest.mark.parametrize(
    "fields",
    [
        {"email": EMAIL, "password": "wrong"},
        {"email": EMAIL, "password": PASSWORD.upper()},
        {"email": "someone@else.example", "password": PASSWORD},
        {"email": EMAIL, "password": ""},
        {"email": EMAIL},
        {},
    ],
)
def test_a_wrong_email_or_password_opens_nothing(stranger, fields):
    response = stranger.post("/sign-in", data=fields)

    assert response.status_code == 401
    assert "Wrong email or password." in response.text
    assert "set-cookie" not in response.headers
    assert stranger.get("/console").status_code == 303


def test_with_no_password_set_nobody_gets_in_not_even_with_an_empty_one(stranger, monkeypatch):
    monkeypatch.setattr(config, "CONSOLE_PASSWORD", "")

    assert stranger.post("/sign-in", data={"email": EMAIL, "password": ""}).status_code == 401
    assert stranger.post("/sign-in", data={"email": EMAIL}).status_code == 401


def test_the_cookie_is_hidden_from_scripts_and_is_not_sent_along_from_other_sites(stranger):
    cookie = stranger.post("/sign-in", data={"email": EMAIL, "password": PASSWORD}).headers["set-cookie"].lower()

    assert "httponly" in cookie and "samesite=lax" in cookie
    assert "secure" not in cookie  # this test's browser talks plain http, as a laptop does


def test_on_the_https_site_the_cookie_is_only_ever_sent_over_https(stranger):
    signed_in = stranger.post(
        "/sign-in", data={"email": EMAIL, "password": PASSWORD}, headers={"x-forwarded-proto": "https"}
    )

    assert "secure" in signed_in.headers["set-cookie"].lower()


def test_the_database_keeps_a_hash_of_the_token_and_not_the_token(browser):
    token = browser.cookies[sessions.COOKIE]
    with db.transaction() as connection:
        saved = [tuple(row) for row in connection.execute("SELECT * FROM sessions")]

    assert len(saved) == 1 and len(token) >= 40
    assert token not in str(saved)


def test_a_made_up_token_opens_nothing(stranger):
    stranger.cookies.set(sessions.COOKIE, "made-up")

    assert stranger.get("/console").status_code == 303
    assert sessions.who("made-up") is None and sessions.who(None) is None and sessions.who("") is None


def test_signing_out_ends_the_session_even_for_a_copy_of_the_cookie(browser):
    token = browser.cookies[sessions.COOKIE]

    assert browser.post("/sign-out").headers["location"] == "/sign-in"

    copy = TestClient(app, follow_redirects=False)
    copy.cookies.set(sessions.COOKIE, token)
    assert browser.get("/console").status_code == 303
    assert copy.get("/console").status_code == 303


def test_a_session_ends_by_itself_after_twelve_hours(browser, wall):
    wall.forward(hours=11, minutes=59)
    assert browser.get("/console").status_code == 200

    wall.forward(minutes=2)
    assert browser.get("/console").status_code == 303


def test_signing_in_clears_out_the_sessions_that_have_run_out(wall):
    sessions.begin(EMAIL)
    wall.forward(hours=13)
    sessions.begin(EMAIL)

    with db.transaction() as connection:
        assert connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1


def test_the_demo_button_is_offered_and_works_only_when_it_is_switched_on(stranger, monkeypatch):
    assert "demo account" not in stranger.get("/sign-in").text
    assert stranger.post("/sign-in/demo").status_code == 404

    monkeypatch.setattr(config, "DEMO_SIGN_IN", True)

    assert "Continue with the demo account" in stranger.get("/sign-in").text
    assert stranger.post("/sign-in/demo").headers["location"] == "/console"
    assert stranger.get("/console").status_code == 200


def test_the_password_is_not_in_any_page(stranger, browser, chat, monkeypatch):
    monkeypatch.setattr(config, "DEMO_SIGN_IN", True)
    pages = [stranger.get("/sign-in").text, browser.get("/console").text, page_of(browser, chat)]
    pages.append(stranger.post("/sign-in", data={"email": EMAIL, "password": "wrong"}).text)

    assert all(PASSWORD not in page for page in pages)


# The list


def test_the_list_shows_the_chats_with_the_most_recently_active_first(browser, fake_tms, wall):
    first = new_chat(fake_tms, "AWB-FIRST")
    wall.forward(minutes=1)
    new_chat(fake_tms, "AWB-SECOND")
    wall.forward(minutes=1)
    say(first, "hello")

    rows, total = desk.chats(TENANT)
    page = browser.get("/console").text

    assert ([row["awb"] for row in rows], total) == (["AWB-FIRST", "AWB-SECOND"], 2)
    assert page.index("AWB-FIRST") < page.index("AWB-SECOND")
    assert rows[0]["customer"] == "Asha" and rows[0]["reason_code"] == "CUSTOMER_NOT_REACHABLE"


def test_a_chat_of_another_tms_account_is_not_shown_and_cannot_be_touched(browser, fake_tms, chat):
    theirs = new_chat(fake_tms, "AWB-THEIRS", key=ANOTHER_ACCOUNT, reason_code="ADDRESS_ISSUE")

    assert "AWB-THEIRS" not in browser.get("/console").text and "Address issue" not in browser.get("/console").text
    assert browser.get(f"/console/chats/{theirs}").status_code == 404
    for action in ("take-over", "hand-back", "reply"):
        assert browser.post(f"/console/chats/{theirs}/{action}", data={"text": "hello"}).status_code == 404
    assert kinds(theirs) == ["started", "reply_out"]
    assert desk.numbers(TENANT)["contacted"] == 1
    assert desk.reasons(TENANT) == ["CUSTOMER_NOT_REACHABLE"]
    assert desk.reasons(tenant_of(ANOTHER_ACCOUNT)) == ["ADDRESS_ISSUE"]


def test_with_no_tms_account_set_the_console_is_empty(browser, chat, monkeypatch):
    monkeypatch.setattr(config, "TMS_API_KEY", "")

    assert "AWB1" not in browser.get("/console").text
    assert browser.get(f"/console/chats/{chat}").status_code == 404


@pytest.fixture
def one_of_each(fake_tms):
    """Five chats: untouched, booked, opted out, flagged and taken over."""
    booked, stopped = new_chat(fake_tms, "AWB-BOOKED"), new_chat(fake_tms, "AWB-STOPPED")
    flagged, taken = new_chat(fake_tms, "AWB-FLAGGED"), new_chat(fake_tms, "AWB-TAKEN")
    new_chat(fake_tms, "AWB-UNTOUCHED")
    say(booked, "tomorrow evening")
    say(booked, "yes")
    say(stopped, "STOP")
    say(flagged, "You are all useless")
    conversation.take_over(taken, TENANT, EMAIL)


@pytest.mark.parametrize(
    "status, shown",
    [
        ("open", {"AWB-UNTOUCHED", "AWB-FLAGGED", "AWB-TAKEN"}),
        ("flagged", {"AWB-FLAGGED"}),
        ("taken_over", {"AWB-TAKEN"}),
        ("resolved", {"AWB-BOOKED"}),
        ("opted_out", {"AWB-STOPPED"}),
        (None, {"AWB-UNTOUCHED", "AWB-FLAGGED", "AWB-TAKEN", "AWB-BOOKED", "AWB-STOPPED"}),
        ("no such status", {"AWB-UNTOUCHED", "AWB-FLAGGED", "AWB-TAKEN", "AWB-BOOKED", "AWB-STOPPED"}),
    ],
)
def test_the_status_filter(browser, one_of_each, status, shown):
    rows, total = desk.chats(TENANT, status=status)
    page = browser.get("/console", params={"status": status} if status else {}).text

    assert {row["awb"] for row in rows} == shown and total == len(shown)
    everything = ("AWB-UNTOUCHED", "AWB-FLAGGED", "AWB-TAKEN", "AWB-BOOKED", "AWB-STOPPED")
    assert {awb for awb in everything if awb in page} == shown


def test_the_reason_filter_offers_the_reasons_there_are_and_shows_only_the_one_picked(browser, fake_tms, chat):
    new_chat(fake_tms, "AWB-ADDRESS", reason_code="ADDRESS_ISSUE")
    stopped = new_chat(fake_tms, "AWB-ADDRESS-STOPPED", reason_code="ADDRESS_ISSUE")
    say(stopped, "STOP")

    by_reason, _ = desk.chats(TENANT, reason="ADDRESS_ISSUE")
    by_both, total = desk.chats(TENANT, status="opted_out", reason="ADDRESS_ISSUE")
    page = browser.get("/console", params={"reason": "ADDRESS_ISSUE"}).text

    assert desk.reasons(TENANT) == ["ADDRESS_ISSUE", "CUSTOMER_NOT_REACHABLE"]
    assert {row["awb"] for row in by_reason} == {"AWB-ADDRESS", "AWB-ADDRESS-STOPPED"}
    assert ([row["awb"] for row in by_both], total) == (["AWB-ADDRESS-STOPPED"], 1)
    assert "AWB-ADDRESS" in page and "AWB1" not in page
    assert desk.chats(TENANT, reason="'; DROP TABLE conversations; --") == ([], 0)


def test_the_list_comes_a_page_at_a_time(browser, fake_tms, monkeypatch, wall):
    monkeypatch.setattr(desk, "PAGE_SIZE", 2)
    for awb in ("AWB-A", "AWB-B", "AWB-C"):
        new_chat(fake_tms, awb)
        wall.forward(minutes=1)

    pages = [[row["awb"] for row in desk.chats(TENANT, page=page)[0]] for page in (1, 2, 3)]
    second = browser.get("/console", params={"page": 2}).text

    assert pages == [["AWB-C", "AWB-B"], ["AWB-A"], []]
    assert desk.chats(TENANT, page=2)[1] == 3
    assert "AWB-A" in second and "AWB-C" not in second
    assert "AWB-C" in browser.get("/console", params={"page": 0}).text  # anything below the first page is the first


def test_what_a_customer_typed_is_shown_as_text_and_never_run_as_html(browser, fake_tms):
    chat = new_chat(fake_tms, "AWB-X", name="<b>Asha</b>")
    handle_message(chat, "<script>alert(1)</script>")
    conversation.take_over(chat, TENANT, EMAIL)
    conversation.desk_reply(chat, TENANT, EMAIL, "<img src=x onerror=alert(2)>")

    for page in (browser.get("/console").text, page_of(browser, chat)):
        assert "<b>Asha</b>" not in page and "<script>alert(1)" not in page and "<img src=x" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page_of(browser, chat)
    assert "&lt;b&gt;Asha&lt;/b&gt;" in browser.get("/console").text


# The four numbers


def test_with_no_chats_yet_the_numbers_are_empty_and_the_page_still_opens(browser):
    assert desk.numbers(TENANT) == {
        "contacted": 0,
        "resolved": 0,
        "rescued": 0,
        "rescued_percent": None,
        "minutes_to_resolve": None,
    }
    assert browser.get("/console").status_code == 200


def test_the_four_numbers(browser, fake_tms, wall):
    booked, returned, slow = (new_chat(fake_tms, awb) for awb in ("AWB-BOOKED", "AWB-RETURNED", "AWB-SLOW"))
    stopped = new_chat(fake_tms, "AWB-STOPPED")
    new_chat(fake_tms, "AWB-SILENT")
    wall.forward(minutes=10)
    say(booked, "tomorrow evening")
    say(booked, "yes")
    wall.forward(minutes=20)
    say(returned, "I did not order this, please cancel it")
    say(returned, "Yes, correct")
    say(stopped, "STOP")
    wall.forward(minutes=80)
    say(slow, "tomorrow morning")
    say(slow, "yes")

    # Five deliveries were written to. Three have an outcome on the TMS, after 10, 30
    # and 110 minutes. One of the three is a return, so two of the five were rescued.
    assert desk.numbers(TENANT) == {
        "contacted": 5,
        "resolved": 3,
        "rescued": 2,
        "rescued_percent": 40,
        "minutes_to_resolve": 30.0,
    }
    page = browser.get("/console").text
    assert all(label in page for label in ("Contacted", "Resolved", "Rescued", "Time to resolve"))
    assert "40%" in page and "30 min" in page


def test_a_long_time_to_resolve_is_shown_in_hours(fake_tms, chat, browser, wall):
    wall.forward(minutes=125)
    say(chat, "tomorrow evening")
    say(chat, "yes")

    assert "2 h 5 min" in browser.get("/console").text


def test_a_delivery_resolved_within_the_minute_is_not_shown_as_zero_minutes(fake_tms, chat, browser):
    say(chat, "tomorrow evening")
    say(chat, "yes")

    assert "under 1 min" in browser.get("/console").text


def test_another_accounts_delivery_with_the_same_id_does_not_move_these_numbers(fake_tms, chat):
    new_chat(fake_tms, "AWB1", key=ANOTHER_ACCOUNT)
    with db.transaction() as connection:
        events.record(connection, tenant_of(ANOTHER_ACCOUNT), "NDR-AWB1", "step_result", action="reattempt", result="done")

    assert desk.numbers(tenant_of(ANOTHER_ACCOUNT))["resolved"] == 1
    assert desk.numbers(TENANT)["resolved"] == 0


def test_an_outcome_the_tms_has_not_confirmed_is_not_counted_as_resolved(fake_tms, chat, timer):
    promise(chat, fake_tms)
    fake_tms.lose_next_write_responses = 10_000  # and the TMS goes on giving no clear answer
    timer()

    assert desk.numbers(TENANT)["resolved"] == 0


def test_a_second_chat_about_the_same_delivery_is_not_a_second_contact(fake_tms, chat, wall):
    say(chat, "hello")
    wall.forward(minutes=10)
    again = new_chat(fake_tms, "AWB1")
    wall.forward(minutes=5)
    say(again, "tomorrow evening")
    say(again, "yes")

    numbers = desk.numbers(TENANT)
    assert again != chat
    assert (numbers["contacted"], numbers["resolved"]) == (1, 1)
    assert numbers["minutes_to_resolve"] == 15.0  # counted from the first message about the delivery


def test_a_delivery_booked_and_then_opted_out_of_still_counts_as_rescued(fake_tms, chat):
    say(chat, "tomorrow evening")
    say(chat, "yes")
    say(chat, "STOP")

    numbers = desk.numbers(TENANT)
    assert (numbers["resolved"], numbers["rescued"]) == (1, 1)


# One chat


def test_the_chat_page_shows_the_conversation_and_the_timeline_of_the_delivery(browser, chat):
    say(chat, "tomorrow evening")
    say(chat, "yes")

    page = page_of(browser, chat)

    assert "AWB1" in page and "Asha" in page
    assert "tomorrow evening" in page and "Thursday, 24 Dec" in page
    # The opener goes out before the customer writes, and the TMS is written to only after the yes.
    labels = ["Chat opened", "Assistant replied", "Customer wrote", "Assistant decided", "TMS update saved", "TMS answered"]
    assert all(label in page for label in labels)
    assert labels == sorted(labels, key=page.index)  # in the order they happened


def test_a_chat_that_does_not_exist_is_a_404(browser):
    assert browser.get("/console/chats/no-such-chat").status_code == 404
    assert browser.post("/console/chats/no-such-chat/take-over").status_code == 404


def test_the_buttons_on_the_chat_page_take_over_write_and_hand_back(browser, chat):
    assert "Take over" in page_of(browser, chat) and "Hand back" not in page_of(browser, chat)
    assert "Send" not in page_of(browser, chat)  # the assistant has the chat: there is nowhere to write

    response = browser.post(f"/console/chats/{chat}/take-over")

    assert (response.status_code, response.headers["location"]) == (303, f"/console/chats/{chat}")
    assert "Hand back" in page_of(browser, chat) and "Take over" not in page_of(browser, chat)
    assert "Send" in page_of(browser, chat)

    browser.post(f"/console/chats/{chat}/reply", data={"text": "We will call you at noon."})

    assert "We will call you at noon." in page_of(browser, chat)
    assert history(chat)[-1] == {"kind": "desk_reply", "detail": {"text": "We will call you at noon.", "by": EMAIL}}

    browser.post(f"/console/chats/{chat}/hand-back")

    assert "Take over" in page_of(browser, chat) and "Hand back" not in page_of(browser, chat)
    assert "Send" not in page_of(browser, chat)
    assert kinds(chat)[-3:] == ["taken_over", "desk_reply", "handed_back"]


def test_the_timeline_shows_a_desk_message_as_it_was_written_and_then_who_wrote_it(browser, taken):
    conversation.desk_reply(taken, TENANT, EMAIL, "We will call you at noon.")

    assert f"We will call you at noon. (by: {EMAIL})" in page_of(browser, taken)


def test_the_page_of_a_chat_whose_customer_said_stop_offers_no_way_to_write(browser, chat):
    say(chat, "STOP")

    assert "Take over" not in page_of(browser, chat) and "Send" not in page_of(browser, chat)


def test_a_chat_whose_customer_said_stop_during_a_takeover_can_only_be_handed_back(browser, taken):
    say(taken, "STOP")

    page = page_of(browser, taken)
    assert "Hand back" in page and "Send" not in page and "Take over" not in page


# Takeover


def test_taking_a_chat_over_marks_it_and_puts_on_record_who_did(taken):
    assert row(taken)["taken_over_by"] == EMAIL
    assert history(taken)[-1] == {"kind": "taken_over", "detail": {"by": EMAIL}}


def test_taking_over_a_chat_someone_already_has_changes_nothing(taken):
    assert conversation.take_over(taken, TENANT, "second@dellivery.example") == "done"

    assert row(taken)["taken_over_by"] == EMAIL
    assert kinds(taken).count("taken_over") == 1


def test_while_a_person_has_the_chat_the_assistant_says_nothing_and_writes_nothing(taken, fake_tms):
    for text in ("tomorrow evening", "yes", "You are all useless", "what is this about?", "x" * 5000):
        assert handle_message(taken, text) == []

    assert kinds(taken)[-5:] == ["message_in"] * 5  # each one is on record for the person to answer
    assert fake_tms.write_keys == []
    assert row(taken)["flagged"] is None and row(taken)["state"] == "open"


def test_the_eval_endpoint_answers_with_no_messages_while_a_person_has_the_chat(taken):
    response = TestClient(app).post(f"/api/eval/conversations/{taken}/messages", json={"text": "tomorrow evening"})

    assert (response.status_code, response.json()) == (200, {"messages": []})


def test_a_yes_during_a_takeover_does_not_book_what_was_read_back_before_it(chat, fake_tms):
    say(chat, "tomorrow evening")
    conversation.take_over(chat, TENANT, EMAIL)

    assert handle_message(chat, "yes") == []
    assert fake_tms.write_keys == []
    assert row(chat)["state"] == "awaiting_confirmation"


def test_the_model_is_not_asked_while_a_person_has_the_chat(chat, fake_model):
    say(chat, "hmm, let me think about what suits me")
    asked_before = len(fake_model.prompts)
    conversation.take_over(chat, TENANT, EMAIL)

    handle_message(chat, "hmm, let me think about what suits me")

    assert asked_before == 1
    assert len(fake_model.prompts) == asked_before


def test_a_message_during_a_takeover_counts_as_activity_on_the_chat(taken, wall):
    before = row(taken)["updated_at"]
    wall.forward(minutes=5)

    handle_message(taken, "are you there?")

    assert row(taken)["updated_at"] > before


def test_stop_is_obeyed_even_while_a_person_has_the_chat(taken, fake_tms):
    assert handle_message(taken, "STOP") == [english("opted_out")]

    assert row(taken)["state"] == "opted_out"
    assert fake_tms.shipments["AWB1"]["opted_out"] is True
    assert handle_message(taken, "hello again") == []


def test_no_reminder_and_no_flag_while_a_person_has_the_chat(taken, wall, timer):
    for _ in range(3):
        wall.forward(minutes=config.REMINDER_AFTER_MINUTES + 1)
        timer()

    assert "reminder" not in kinds(taken) and "flagged" not in kinds(taken)
    assert row(taken)["flagged"] is None


def test_a_booking_the_customer_was_promised_is_still_finished_during_a_takeover(chat, fake_tms, timer):
    promise(chat, fake_tms)
    conversation.take_over(chat, TENANT, EMAIL)

    timer()

    done = english("done_reattempt", day="Thursday, 24 Dec", slot="evening")
    assert row(chat)["state"] == "closed"
    assert history(chat)[-1] == {"kind": "reply_out", "detail": {"text": done, "late": True}}
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1


def test_handing_back_lets_the_assistant_answer_again(taken):
    assert conversation.hand_back(taken, TENANT, EMAIL) == "done"

    assert row(taken)["taken_over_by"] is None
    assert history(taken)[-1] == {"kind": "handed_back", "detail": {"by": EMAIL}}
    assert say(taken, "tomorrow evening").startswith("To confirm")


def test_handing_one_chat_back_leaves_another_with_the_desk(taken, fake_tms):
    other = new_chat(fake_tms, "AWB-OTHER")
    conversation.take_over(other, TENANT, EMAIL)

    conversation.hand_back(taken, TENANT, EMAIL)

    assert (row(taken)["taken_over_by"], row(other)["taken_over_by"]) == (None, EMAIL)


def test_handing_back_a_chat_nobody_took_changes_nothing(chat):
    assert conversation.hand_back(chat, TENANT, EMAIL) == "done"

    assert kinds(chat) == ["started", "reply_out"]


def test_a_read_back_from_before_the_takeover_cannot_be_said_yes_to_after_it(chat, fake_tms):
    say(chat, "tomorrow evening")
    conversation.take_over(chat, TENANT, EMAIL)
    conversation.hand_back(chat, TENANT, EMAIL)

    assert (row(chat)["state"], row(chat)["proposal"], row(chat)["proposed_date"]) == ("open", None, None)
    assert say(chat, "yes") == english("ask_day_and_slot")
    assert fake_tms.write_keys == []


def test_handing_back_keeps_a_booking_that_is_still_being_confirmed(chat, fake_tms, timer):
    promise(chat, fake_tms)
    fake_tms.lose_next_write_responses = 10_000  # the TMS still gives no clear answer
    conversation.take_over(chat, TENANT, EMAIL)
    timer()

    conversation.hand_back(chat, TENANT, EMAIL)

    assert row(chat)["state"] == "awaiting_confirmation" and row(chat)["promised_at"] is not None

    fake_tms.lose_next_write_responses = 0
    timer()

    assert row(chat)["state"] == "closed"
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1


def test_handing_back_a_closed_chat_leaves_what_was_done(chat):
    say(chat, "tomorrow evening")
    say(chat, "yes")
    conversation.take_over(chat, TENANT, EMAIL)

    conversation.hand_back(chat, TENANT, EMAIL)

    assert (row(chat)["state"], row(chat)["proposal"]) == ("closed", "reattempt")
    assert say(chat, "hello") == english("status_reattempt", day="Thursday, 24 Dec", slot="evening")


def test_after_a_hand_back_the_customer_gets_the_full_wait_before_a_reminder(taken, wall, timer):
    wall.forward(minutes=config.REMINDER_AFTER_MINUTES + 10)
    conversation.hand_back(taken, TENANT, EMAIL)

    wall.forward(minutes=config.REMINDER_AFTER_MINUTES - 1)
    timer()
    assert "reminder" not in kinds(taken)

    wall.forward(minutes=2)
    timer()
    assert kinds(taken).count("reminder") == 1


def test_the_desk_can_write_to_the_customer_once_it_has_taken_the_chat(taken, wall):
    before = row(taken)["updated_at"]
    wall.forward(minutes=1)

    assert conversation.desk_reply(taken, TENANT, EMAIL, "  We will call you at noon.  ") == "sent"

    assert history(taken)[-1] == {"kind": "desk_reply", "detail": {"text": "We will call you at noon.", "by": EMAIL}}
    assert row(taken)["updated_at"] > before


def test_the_desk_cannot_write_into_a_chat_the_assistant_still_has(chat):
    assert conversation.desk_reply(chat, TENANT, EMAIL, "We will call you at noon.") == "not_taken_over"

    assert kinds(chat) == ["started", "reply_out"]


def test_nobody_writes_to_a_customer_who_said_stop(taken):
    say(taken, "STOP")

    assert conversation.desk_reply(taken, TENANT, EMAIL, "One last thing") == "opted_out"
    assert kinds(taken)[-1] == "reply_out"  # the last thing sent is the answer to the STOP


def test_a_chat_whose_customer_said_stop_cannot_be_taken_over(chat):
    say(chat, "STOP")

    assert conversation.take_over(chat, TENANT, EMAIL) == "opted_out"
    assert row(chat)["taken_over_by"] is None and "taken_over" not in kinds(chat)


@pytest.mark.parametrize("text, why", [("", "empty"), ("  \n ", "empty"), ("x" * 4001, "too_long")])
def test_an_empty_or_overlong_message_from_the_desk_is_not_sent(taken, text, why):
    assert conversation.desk_reply(taken, TENANT, EMAIL, text) == why

    assert kinds(taken)[-1] == "taken_over"


def test_the_longest_message_the_desk_can_send_is_as_long_as_the_longest_a_customer_can(taken):
    assert conversation.desk_reply(taken, TENANT, EMAIL, "x" * conversation.LONGEST_MESSAGE) == "sent"


def test_the_desks_actions_need_the_chat_to_exist_and_to_belong_to_the_account(chat):
    for chat_id, tenant in (("no-such-chat", TENANT), (chat, tenant_of(ANOTHER_ACCOUNT))):
        assert conversation.take_over(chat_id, tenant, EMAIL) is None
        assert conversation.hand_back(chat_id, tenant, EMAIL) is None
        assert conversation.desk_reply(chat_id, tenant, EMAIL, "hello") is None

    assert kinds(chat) == ["started", "reply_out"]
    assert "no-such-chat" not in conversation._locks


@pytest.mark.parametrize("action", ["take_over", "desk_reply", "hand_back"])
def test_the_desk_waits_its_turn_while_a_message_is_being_handled(fake_tms, action):
    chat = new_chat(fake_tms, "AWB1")
    if action != "take_over":
        conversation.take_over(chat, TENANT, EMAIL)
    before = kinds(chat)
    act = {
        "take_over": lambda: conversation.take_over(chat, TENANT, EMAIL),
        "desk_reply": lambda: conversation.desk_reply(chat, TENANT, EMAIL, "We will call you."),
        "hand_back": lambda: conversation.hand_back(chat, TENANT, EMAIL),
    }[action]
    lock = conversation._lock_for(chat)
    lock.acquire()  # as a message being handled does
    desk = threading.Thread(target=act)
    desk.start()
    time.sleep(0.3)  # the desk has found the chat and is waiting for its turn

    assert kinds(chat) == before  # nothing has been done to the chat yet

    lock.release()
    desk.join()
    assert kinds(chat) == before + [{"take_over": "taken_over", "desk_reply": "desk_reply", "hand_back": "handed_back"}[action]]


def test_a_message_and_a_takeover_at_the_same_moment_never_leave_an_answer_after_the_takeover(fake_tms):
    for number in range(12):
        chat = new_chat(fake_tms, f"AWB-{number}")

        at_the_same_moment(
            [lambda: handle_message(chat, "tomorrow evening"), lambda: conversation.take_over(chat, TENANT, EMAIL)]
        )

        after_it = kinds(chat)[kinds(chat).index("taken_over") :]
        assert row(chat)["taken_over_by"] == EMAIL
        assert "reply_out" not in after_it and "decided" not in after_it
