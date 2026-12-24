"""The page a customer chats on: what it shows, what sending from it does, and who can open it.

    the link      whoever has a chat's address has that one chat, with no sign-in. Nothing else is behind it
    what it shows the customer's own messages and everything we sent them, in order, and nothing of our own workings
    sending       a message typed here goes through the assistant like any other, so every rule holds
    news          a reminder, a late confirmation or a message from the desk arrives without a reload
    the switch    the page is off unless it is switched on
"""

import html
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import background, budget, config, conversation, customer, db, replies
from app.main import app
from app.tms import MAX_ATTEMPTS, tenant_of
from tests.fake_tms import GOOD_KEY

TENANT = tenant_of(GOOD_KEY)
EMAIL, PASSWORD = "desk@dellivery.example", "only-for-these-tests"
ANOTHER_ACCOUNT = "the-key-of-another-tms-account"
NO_SUCH_CHAT = "0" * 32  # shaped like a chat's id, and never one
ROOT = Path(__file__).parent.parent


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
def page_switched_on(monkeypatch):
    monkeypatch.setattr(config, "CUSTOMER_CHAT_ENABLED", True)


@pytest.fixture
def visitor():
    """A browser that has never signed in to anything."""
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def timer(wall):
    """One round of the timer's work, at the time on the wall."""
    return lambda: background.run_once(now=wall.now)


@pytest.fixture
def chat(fake_tms):
    """A new conversation about the failed delivery AWB1. The customer has said nothing yet."""
    return new_chat(fake_tms, "AWB1")


def new_chat(fake_tms, awb, key=GOOD_KEY, **order):
    ndr = fake_tms.ndrs.get(awb) or fake_tms.add_ndr(awb, **order)
    return conversation.start(ndr, key)[0]


def page_of(visitor, chat):
    return visitor.get(f"/chat/{chat}").text


def send(visitor, chat, text):
    return visitor.post(f"/chat/{chat}", data={"text": text})


def bubbles(page):
    """Every message on a page, top to bottom: whose it is, and its words."""
    found = re.findall(r'<div class="bubble (mine|ours)">\s*<p>(.*?)</p>', page, re.S)
    return [(side, html.unescape(text)) for side, text in found]


def mark_of(page):
    return re.search(r'data-mark="([^"]*)"', page).group(1)


def notice_is_shown(page):
    return 'id="notice"' in page and 'id="notice" role="alert" hidden' not in page


def history(chat):
    """Every event of one conversation, oldest first."""
    with db.transaction() as connection:
        rows = connection.execute("SELECT kind, detail FROM events WHERE conversation_id = ? ORDER BY id", (chat,)).fetchall()
    return [{"kind": row["kind"], "detail": json.loads(row["detail"])} for row in rows]


def kinds(chat):
    return [event["kind"] for event in history(chat)]


def number_of_events():
    with db.transaction() as connection:
        return connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]


def english(situation, **blanks):
    return replies.say("en", situation, **blanks)


def opener_of(chat):
    return history(chat)[1]["detail"]["text"]


# The link


def test_whoever_has_the_link_sees_the_chat_with_no_sign_in(visitor, chat):
    response = visitor.get(f"/chat/{chat}")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert bubbles(response.text) == [("ours", opener_of(chat))]
    assert "set-cookie" not in response.headers


def test_a_link_that_leads_to_no_chat_is_a_plain_page_that_says_so(visitor, chat):
    made_up, nonsense = visitor.get(f"/chat/{NO_SUCH_CHAT}"), visitor.get("/chat/nothing-like-an-id")

    assert (made_up.status_code, nonsense.status_code) == (404, 404)
    assert made_up.headers["content-type"].startswith("text/html")
    assert "Chat not found" in made_up.text and made_up.text == nonsense.text
    assert "<form" not in made_up.text and "<textarea" not in made_up.text and 'class="bubble' not in made_up.text


def test_a_link_to_no_chat_stays_a_404_whatever_is_asked_of_it(visitor, chat):
    asked_for_news = visitor.get(f"/chat/{NO_SUCH_CHAT}?after={mark_of(page_of(visitor, chat))}")
    written_to = send(visitor, NO_SUCH_CHAT, "tomorrow evening")
    before = number_of_events()

    assert (asked_for_news.status_code, written_to.status_code) == (404, 404)
    assert "Chat not found" in written_to.text
    assert number_of_events() == before == 2  # only what opening the real chat wrote


def test_the_page_is_kept_out_of_caches_search_engines_and_other_sites_logs(visitor, chat):
    for response in (
        visitor.get(f"/chat/{chat}"),
        visitor.get(f"/chat/{chat}?after={mark_of(page_of(visitor, chat))}"),
        send(visitor, chat, "hello"),
        visitor.get(f"/chat/{NO_SUCH_CHAT}"),
    ):
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-robots-tag"] == "noindex"


def test_the_page_never_shows_another_chat(visitor, chat, fake_tms):
    send(visitor, chat, "hello from the first chat")
    other_delivery = new_chat(fake_tms, "AWB2", name="Ravi")
    send(visitor, other_delivery, "day after tomorrow morning")
    same_delivery_again = new_chat(fake_tms, "AWB1")  # the first one was answered, so this is a new chat
    send(visitor, same_delivery_again, "tomorrow evening")
    another_account = new_chat(fake_tms, "AWB3", key=ANOTHER_ACCOUNT, name="Meena")

    assert len({chat, other_delivery, same_delivery_again, another_account}) == 4
    first = page_of(visitor, chat)
    assert [text for side, text in bubbles(first) if side == "mine"] == ["hello from the first chat"]
    assert "Ravi" not in first and "Meena" not in first and "day after tomorrow" not in first
    assert "tomorrow evening" not in first and english("is_this_correct") not in first
    assert [text for side, text in bubbles(page_of(visitor, same_delivery_again)) if side == "mine"] == ["tomorrow evening"]
    assert [text for side, text in bubbles(page_of(visitor, other_delivery)) if side == "mine"] == ["day after tomorrow morning"]
    for page in (first, page_of(visitor, other_delivery), page_of(visitor, another_account)):
        assert len(re.findall(r"/chat/[0-9a-f]{32}", page)) == 1  # its own address, to send to, and no other


# What it shows


def test_both_sides_are_shown_in_the_order_they_were_written(visitor, chat):
    send(visitor, chat, "tomorrow evening")
    send(visitor, chat, "no")

    shown = bubbles(page_of(visitor, chat))

    assert [side for side, _ in shown] == ["ours", "mine", "ours", "mine", "ours"]
    assert shown[0] == ("ours", opener_of(chat))
    assert shown[1] == ("mine", "tomorrow evening")
    assert shown[3] == ("mine", "no")
    assert [text for _, text in shown] == [event["detail"]["text"] for event in history(chat) if "text" in event["detail"]]


def test_the_reminder_is_shown_as_a_message_from_us(visitor, chat, wall, timer):
    wall.forward(minutes=31)
    timer()

    shown = bubbles(page_of(visitor, chat))

    assert kinds(chat)[-1] == "reminder"
    assert shown[-1] == ("ours", history(chat)[-1]["detail"]["text"])
    assert shown[-1][1].startswith(english("still_waiting"))


def test_a_confirmation_that_comes_late_is_shown_once_it_is_there(visitor, chat, fake_tms, timer):
    send(visitor, chat, "tomorrow evening")
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS
    send(visitor, chat, "yes")
    assert bubbles(page_of(visitor, chat))[-1] == ("ours", english("not_confirmed_yet"))

    timer()

    late = history(chat)[-1]
    assert late["kind"] == "reply_out" and late["detail"]["late"] is True
    assert bubbles(page_of(visitor, chat))[-1] == ("ours", late["detail"]["text"])
    assert fake_tms.shipments["AWB1"]["next_attempt"] is not None


def test_a_message_from_the_desk_looks_like_any_other_message_from_us(visitor, chat):
    conversation.take_over(chat, TENANT, EMAIL)
    conversation.desk_reply(chat, TENANT, EMAIL, "We will call you at noon.")

    page = page_of(visitor, chat)

    assert bubbles(page)[-1] == ("ours", "We will call you at noon.")
    assert EMAIL not in page and "desk" not in page.lower()


def test_nothing_of_our_own_workings_is_on_the_page(visitor, chat, wall, timer):
    send(visitor, chat, "tomorrow evening")
    wall.forward(minutes=31)
    timer()
    wall.forward(minutes=31)
    timer()  # the chat is now flagged for the desk
    conversation.take_over(chat, TENANT, EMAIL)
    assert kinds(chat)[-2:] == ["flagged", "taken_over"]

    page = page_of(visitor, chat)

    for ours_alone in (
        "no reply after a reminder", "Flagged", "Taken over", EMAIL, "NDR-AWB1", "AWB1", GOOD_KEY, TENANT,
        "NDR Rescue", "console", "Timeline", "CUSTOMER_NOT_REACHABLE", "awaiting_confirmation", "rule",
        "decided", "9000000000", "12 Lake Road",
    ):  # fmt: skip
        assert ours_alone not in page


def test_the_page_links_nowhere_and_loads_nothing_from_elsewhere(visitor, chat):
    page = page_of(visitor, chat)

    assert "<a " not in page and "http" not in page and " src=" not in page
    assert "Dellivery" in page


def test_every_text_is_shown_as_text_and_never_run(visitor, fake_tms):
    chat = new_chat(fake_tms, "AWB9", name="<b>Asha</b>")
    send(visitor, chat, '<script>alert("mine")</script>')
    conversation.take_over(chat, TENANT, EMAIL)
    conversation.desk_reply(chat, TENANT, EMAIL, "<img src=x onerror=alert(1)> & more")

    page = page_of(visitor, chat)

    assert "<b>Asha</b>" not in page and "&lt;b&gt;Asha&lt;/b&gt;" in page
    assert "<script>alert(" not in page and "<img" not in page
    assert ("mine", '<script>alert("mine")</script>') in bubbles(page)
    assert bubbles(page)[-1] == ("ours", "<img src=x onerror=alert(1)> & more")


def test_times_are_shown_in_indian_time_with_the_day_above_the_first_message_of_each_day(visitor, fake_tms, wall):
    wall.now = datetime(2026, 12, 24, 17, 45, tzinfo=timezone.utc)  # 23:15 in India
    chat = new_chat(fake_tms, "AWB1")
    wall.forward(minutes=10)
    send(visitor, chat, "hello")  # 23:25
    wall.forward(hours=1)
    send(visitor, chat, "hello again")  # 00:25 the next day

    page = page_of(visitor, chat)

    assert re.findall(r"<time>(.*?)</time>", page) == ["23:15", "23:25", "23:25", "00:25", "00:25"]
    assert re.findall(r'<p class="day">(.*?)</p>', page) == ["24 Dec", "25 Dec"]


@pytest.mark.parametrize("language, tag", [("en", "en"), ("hinglish", "hi-Latn"), ("hi", "hi"), ("ta", "ta")])
def test_the_few_words_on_the_page_are_in_the_language_of_the_chat(visitor, fake_tms, language, tag):
    page = page_of(visitor, new_chat(fake_tms, "AWB7", language=language))
    words = customer.WORDS[language]

    assert f'<html lang="{tag}">' in page
    assert f'placeholder="{words["message"]}"' in page and f'aria-label="{words["message"]}"' in page
    assert f'<button aria-label="{words["send"]}">' in page
    assert f'<p id="notice" role="alert" hidden>{words["not_sent"]}</p>' in page


@pytest.mark.parametrize("language", ["hi", "ta"])
def test_a_page_in_hindi_or_tamil_has_none_of_the_english_words(visitor, fake_tms, language):
    page = page_of(visitor, new_chat(fake_tms, "AWB7", language=language))

    assert 'placeholder="Message"' not in page and 'aria-label="Send"' not in page
    assert customer.WORDS["en"]["not_sent"] not in page


def test_the_day_is_written_in_the_language_of_the_chat(visitor, fake_tms, wall):
    wall.now = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)
    tamil, english = new_chat(fake_tms, "AWB7", language="ta"), new_chat(fake_tms, "AWB1")
    december = replies.MONTHS["ta"][11]

    assert re.findall(r'<p class="day">(.*?)</p>', page_of(visitor, tamil)) == [f"24 {december}"]
    assert re.findall(r'<p class="day">(.*?)</p>', page_of(visitor, english)) == ["24 Dec"]
    assert december != "Dec"


def test_every_language_a_chat_can_be_in_has_all_the_words_of_the_page():
    from app import language

    assert set(customer.WORDS) == set(language.LANGUAGES) == set(customer.HTML_LANGUAGES)
    for words in customer.WORDS.values():
        assert set(words) == set(customer.WORDS["en"]) and all(words.values())


# Sending


def test_a_message_typed_on_the_page_goes_through_the_assistant(visitor, chat):
    response = send(visitor, chat, "tomorrow evening")

    assert (response.status_code, response.headers["location"]) == (303, f"/chat/{chat}")
    assert kinds(chat)[2:] == ["message_in", "decided", "reply_out"]
    assert history(chat)[2]["detail"] == {"text": "tomorrow evening"}
    shown = bubbles(page_of(visitor, chat))
    assert shown[1] == ("mine", "tomorrow evening")
    assert shown[2][0] == "ours" and shown[2][1].endswith(english("is_this_correct"))


def test_a_yes_on_the_page_books_the_delivery_with_the_tms(visitor, chat, fake_tms):
    send(visitor, chat, "tomorrow evening")
    assert fake_tms.shipments["AWB1"]["next_attempt"] is None  # nothing is written before the yes

    send(visitor, chat, "yes")

    assert fake_tms.shipments["AWB1"]["next_attempt"]["slot"] == "evening"
    assert len(fake_tms.write_keys) == 1
    assert bubbles(page_of(visitor, chat))[-1][0] == "ours"


def test_spaces_around_a_message_are_dropped(visitor, chat):
    send(visitor, chat, "   tomorrow evening \n")

    assert history(chat)[2]["detail"] == {"text": "tomorrow evening"}


@pytest.mark.parametrize("nothing", ["", "   ", "\n\t "])
def test_a_message_with_nothing_in_it_is_not_sent(visitor, chat, nothing):
    response = send(visitor, chat, nothing)

    assert (response.status_code, response.headers["location"]) == (303, f"/chat/{chat}")
    assert kinds(chat) == ["started", "reply_out"]


def test_a_post_without_the_message_field_sends_nothing(visitor, chat):
    response = visitor.post(f"/chat/{chat}", data={"words": "tomorrow evening"})

    assert response.status_code == 303
    assert kinds(chat) == ["started", "reply_out"]


def test_stop_typed_on_the_page_is_obeyed_and_the_box_to_write_in_goes_away(visitor, chat, fake_tms):
    assert "<form" in page_of(visitor, chat) and "<textarea" in page_of(visitor, chat)

    send(visitor, chat, "STOP")

    page = page_of(visitor, chat)
    assert fake_tms.shipments["AWB1"]["opted_out"] is True
    assert bubbles(page)[-2:] == [("mine", "STOP"), ("ours", english("opted_out"))]
    assert "<form" not in page and "<textarea" not in page


def test_a_message_posted_after_stop_is_kept_and_never_answered(visitor, chat):
    send(visitor, chat, "STOP")
    said_so_far = kinds(chat)

    response = send(visitor, chat, "tomorrow evening")

    assert response.status_code == 303
    assert kinds(chat)[len(said_so_far) :] == ["message_in", "decided"]
    assert bubbles(page_of(visitor, chat))[-1] == ("mine", "tomorrow evening")


def test_a_chat_that_is_resolved_can_still_be_written_in(visitor, chat):
    send(visitor, chat, "tomorrow evening")
    send(visitor, chat, "yes")
    answered = len(bubbles(page_of(visitor, chat)))

    send(visitor, chat, "is it still coming?")

    page = page_of(visitor, chat)
    assert "<form" in page
    assert len(bubbles(page)) == answered + 2 and bubbles(page)[-1][0] == "ours"


def test_in_a_chat_the_desk_has_taken_the_message_is_kept_and_the_assistant_says_nothing(visitor, chat):
    conversation.take_over(chat, TENANT, EMAIL)
    said_so_far = kinds(chat)

    response = send(visitor, chat, "Where is my parcel?")

    assert response.status_code == 303
    assert kinds(chat)[len(said_so_far) :] == ["message_in"]
    page = page_of(visitor, chat)
    assert bubbles(page)[-1] == ("mine", "Where is my parcel?") and "<form" in page


def test_a_message_longer_than_the_cap_is_cut_and_gets_the_help_reply(visitor, chat):
    response = send(visitor, chat, "a" * (conversation.LONGEST_MESSAGE + 1))

    assert response.status_code == 303
    assert history(chat)[2]["detail"] == {"text": "a" * conversation.LONGEST_MESSAGE, "cut": True}
    assert bubbles(page_of(visitor, chat))[-1] == ("ours", english("help"))
    assert f'maxlength="{conversation.LONGEST_MESSAGE}"' in page_of(visitor, chat)


def test_the_longest_message_in_the_widest_letters_still_fits_in_what_the_page_accepts(visitor, chat):
    widest = "\U0001f600" * conversation.LONGEST_MESSAGE  # four bytes each, twelve characters each in a form

    response = send(visitor, chat, widest)

    assert response.status_code == 303
    assert history(chat)[2]["detail"] == {"text": widest}


def test_a_body_too_big_to_be_a_message_is_refused_and_nothing_is_kept(visitor, chat):
    response = visitor.post(f"/chat/{chat}", content=b"text=" + b"a" * customer.LONGEST_BODY)

    assert response.status_code == 413
    assert kinds(chat) == ["started", "reply_out"]
    assert notice_is_shown(response.text) and bubbles(response.text) == [("ours", opener_of(chat))]
    assert "aaaa" not in response.text


def test_a_form_with_more_fields_than_ours_is_refused(visitor, chat):
    response = visitor.post(f"/chat/{chat}", content="&".join(f"field{number}=1" for number in range(40)))

    assert response.status_code == 400
    assert kinds(chat) == ["started", "reply_out"]


def test_a_send_that_fails_shows_the_chat_again_with_the_words_given_back(visitor, chat, monkeypatch):
    def fail(conversation_id, text):
        raise RuntimeError("the database is locked: secret detail")

    monkeypatch.setattr(conversation, "handle_message", fail)

    response = send(visitor, chat, 'tomorrow </textarea><script>alert("x")</script>')

    assert response.status_code == 503 and response.headers["retry-after"] == "5"
    assert response.headers["content-type"].startswith("text/html")
    assert notice_is_shown(response.text) and english_words("not_sent") in response.text
    assert "tomorrow &lt;/textarea&gt;&lt;script&gt;" in response.text and "<script>alert(" not in response.text
    assert "secret detail" not in response.text and "Traceback" not in response.text and "RuntimeError" not in response.text
    assert bubbles(response.text) == [("ours", opener_of(chat))]


def test_a_send_that_fails_is_written_to_our_log_without_the_customers_words(visitor, chat, monkeypatch, production_logs):
    def fail(conversation_id, text):
        raise RuntimeError("the database is locked")

    monkeypatch.setattr(conversation, "handle_message", fail)

    send(visitor, chat, "tomorrow evening at 12 Lake Road")

    logged = production_logs.getvalue()
    assert "could not be taken" in logged and "RuntimeError" in logged
    assert "Lake Road" not in logged and "tomorrow evening" not in logged


def test_the_notice_is_not_shown_until_a_send_has_failed(visitor, chat):
    send(visitor, chat, "tomorrow evening")

    page = page_of(visitor, chat)

    assert 'id="notice" role="alert" hidden' in page and not notice_is_shown(page)
    assert "<textarea" in page and "></textarea>" in page  # and the box is empty


def test_the_tms_being_down_never_breaks_the_page(visitor, chat, fake_tms):
    send(visitor, chat, "tomorrow evening")
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS

    response = send(visitor, chat, "yes")

    assert response.status_code == 303
    assert bubbles(page_of(visitor, chat))[-1] == ("ours", english("not_confirmed_yet"))


def test_something_breaking_while_a_message_is_acted_on_still_answers_the_customer(visitor, chat, monkeypatch):
    def broken(*anything):
        raise RuntimeError("no")

    monkeypatch.setattr(conversation.policy, "next_step", broken)

    response = send(visitor, chat, "tomorrow evening")

    assert response.status_code == 303
    assert bubbles(page_of(visitor, chat))[-2:] == [("mine", "tomorrow evening"), ("ours", english("trouble"))]


def test_one_message_from_the_page_has_one_time_budget(visitor, chat, monkeypatch):
    seen = []

    def handle(conversation_id, text):
        seen.append(budget.seconds_left())
        return []

    monkeypatch.setattr(conversation, "handle_message", handle)

    send(visitor, chat, "tomorrow evening")
    visitor.get(f"/chat/{chat}")

    assert seen == [config.REQUEST_BUDGET_SECONDS]
    assert budget.seconds_left() == float("inf")  # and it ends with the request


# News


def test_asking_for_news_when_there_is_none_gets_an_empty_answer(visitor, chat):
    mark = mark_of(page_of(visitor, chat))

    response = visitor.get(f"/chat/{chat}?after={mark}")

    assert (response.status_code, response.text) == (204, "")


@pytest.mark.parametrize("mark", ["", "0", "not-a-mark", "99999999"])
def test_asking_for_news_with_any_other_mark_gets_the_page(visitor, chat, mark):
    response = visitor.get(f"/chat/{chat}?after={mark}")

    assert response.status_code == 200 and bubbles(response.text) == [("ours", opener_of(chat))]


def test_a_reminder_is_news(visitor, chat, wall, timer):
    seen = mark_of(page_of(visitor, chat))
    wall.forward(minutes=31)
    timer()

    response = visitor.get(f"/chat/{chat}?after={seen}")

    assert response.status_code == 200 and len(bubbles(response.text)) == 2
    assert visitor.get(f"/chat/{chat}?after={mark_of(response.text)}").status_code == 204


def test_a_message_from_the_desk_is_news(visitor, chat):
    conversation.take_over(chat, TENANT, EMAIL)
    seen = mark_of(page_of(visitor, chat))  # taking over is nothing the customer sees
    assert visitor.get(f"/chat/{chat}?after={seen}").status_code == 204

    conversation.desk_reply(chat, TENANT, EMAIL, "We will call you at noon.")

    response = visitor.get(f"/chat/{chat}?after={seen}")
    assert response.status_code == 200 and bubbles(response.text)[-1] == ("ours", "We will call you at noon.")


def test_a_late_confirmation_is_news(visitor, chat, fake_tms, timer):
    send(visitor, chat, "tomorrow evening")
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS
    send(visitor, chat, "yes")
    seen = mark_of(page_of(visitor, chat))

    timer()

    assert visitor.get(f"/chat/{chat}?after={seen}").status_code == 200


def test_the_customers_own_message_and_its_answer_are_news(visitor, chat):
    seen = mark_of(page_of(visitor, chat))

    send(visitor, chat, "tomorrow evening")

    assert mark_of(page_of(visitor, chat)) != seen


def test_another_chats_news_is_not_this_chats_news(visitor, chat, fake_tms):
    other = new_chat(fake_tms, "AWB2")
    seen = mark_of(page_of(visitor, chat))

    send(visitor, other, "tomorrow evening")

    assert visitor.get(f"/chat/{chat}?after={seen}").status_code == 204


def test_the_box_going_away_is_news_even_when_no_message_came_with_it(visitor, chat):
    seen = mark_of(page_of(visitor, chat))
    with db.transaction() as connection:
        connection.execute("UPDATE conversations SET state = 'opted_out' WHERE id = ?", (chat,))

    response = visitor.get(f"/chat/{chat}?after={seen}")

    assert response.status_code == 200 and "<form" not in response.text


# The switch


def test_switched_off_the_page_does_not_exist(visitor, chat, monkeypatch):
    monkeypatch.setattr(config, "CUSTOMER_CHAT_ENABLED", False)

    looked, wrote = visitor.get(f"/chat/{chat}"), send(visitor, chat, "tomorrow evening")

    assert (looked.status_code, wrote.status_code) == (404, 404)
    assert opener_of(chat) not in looked.text and "Dellivery" not in looked.text
    assert kinds(chat) == ["started", "reply_out"]


@pytest.mark.parametrize("setting, is_on", [(None, False), ("", False), ("0", False), ("yes", False), ("1", True)])
def test_the_page_is_off_unless_it_is_switched_on(setting, is_on):
    # The settings are read once, when the app starts. So this starts a new Python and asks it.
    environment = {name: value for name, value in os.environ.items() if name != "CUSTOMER_CHAT_ENABLED"}
    if setting is not None:
        environment["CUSTOMER_CHAT_ENABLED"] = setting
    ask = "from app import config; print(config.CUSTOMER_CHAT_ENABLED)"

    answer = subprocess.run([sys.executable, "-c", ask], env=environment, capture_output=True, text=True, cwd=ROOT)

    assert answer.stdout.strip() == str(is_on)


@pytest.fixture
def desk_browser(monkeypatch):
    """A browser signed in to the operations console."""
    monkeypatch.setattr(config, "TMS_API_KEY", GOOD_KEY)
    monkeypatch.setattr(config, "CONSOLE_EMAIL", EMAIL)
    monkeypatch.setattr(config, "CONSOLE_PASSWORD", PASSWORD)
    browser = TestClient(app, follow_redirects=False)
    assert browser.post("/sign-in", data={"email": EMAIL, "password": PASSWORD}).status_code == 303
    return browser


def test_the_console_links_each_chat_to_its_customer_view(desk_browser, chat):
    page = desk_browser.get(f"/console/chats/{chat}").text

    assert f'<a href="/chat/{chat}" target="_blank" rel="noopener">Open customer view</a>' in page


def test_the_console_has_no_such_link_while_the_page_is_switched_off(desk_browser, chat, monkeypatch):
    monkeypatch.setattr(config, "CUSTOMER_CHAT_ENABLED", False)

    page = desk_browser.get(f"/console/chats/{chat}").text

    assert "Open customer view" not in page and f"/chat/{chat}" not in page and "Back to deliveries" in page


def english_words(name):
    return customer.WORDS["en"][name]
