"""A database made by an earlier version of the app is brought up to date when the app starts."""

import sqlite3
from datetime import datetime, timedelta, timezone

from app import config, conversation, db, desk, events, sessions

FIRST_VERSION = """
CREATE TABLE conversations (
    id            TEXT PRIMARY KEY,
    tenant        TEXT NOT NULL,
    ndr_id        TEXT NOT NULL,
    awb           TEXT NOT NULL,
    state         TEXT NOT NULL DEFAULT 'open',
    proposed_date TEXT,
    proposed_slot TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
INSERT INTO conversations VALUES ('booked', 'tenant', 'NDR-1', 'AWB1', 'closed', '2026-12-24', 'evening', 'then', 'then');
INSERT INTO conversations VALUES ('waiting', 'tenant', 'NDR-2', 'AWB2', 'awaiting_confirmation', '2026-12-24', 'morning', 'then', 'then');
"""


def an_old_database(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    monkeypatch.setattr(config, "DATABASE_PATH", str(path))
    old = sqlite3.connect(path)
    old.executescript(FIRST_VERSION)
    old.close()


def test_an_old_database_gets_the_new_columns_and_keeps_its_chats(tmp_path, monkeypatch):
    an_old_database(tmp_path, monkeypatch)

    db.create_tables()
    db.create_tables()  # starting the app a second time changes nothing

    waiting = conversation._load("waiting")
    assert (waiting.state, waiting.proposed_slot, waiting.unclear_replies) == ("awaiting_confirmation", "morning", 0)
    assert waiting.line1 is None and waiting.flagged is None
    assert waiting.language == "en"  # the only language there was before
    assert waiting.proposal == "reattempt"  # the only thing that was ever read back before


def test_a_chat_that_was_waiting_for_a_yes_before_the_upgrade_can_still_ask_for_it(tmp_path, monkeypatch):
    an_old_database(tmp_path, monkeypatch)
    db.create_tables()

    reply = conversation.handle_message("waiting", "hmm what")

    assert reply == ["Please reply yes or no. To confirm: we will deliver on Thursday, 24 Dec in the morning. Is this correct?"]


def test_a_chat_that_closed_before_the_upgrade_still_answers_with_what_was_done(tmp_path, monkeypatch):
    an_old_database(tmp_path, monkeypatch)
    db.create_tables()

    reply = conversation.handle_message("booked", "hello")

    assert reply == ["Your delivery is already booked for Thursday, 24 Dec in the evening."]


def test_a_chat_from_before_the_upgrade_has_nothing_to_hide_and_can_still_be_read_by_the_model(tmp_path, monkeypatch, fake_model):
    an_old_database(tmp_path, monkeypatch)
    db.create_tables()

    waiting = conversation._load("waiting")
    assert (waiting.names, waiting.places) == ([], [])

    conversation.handle_message("waiting", "Call me on 98765 43210 about this")

    assert "[phone]" in fake_model.messages[0]  # phones, emails and long numbers are hidden with no list at all


def test_the_count_of_model_calls_for_the_daily_cap_survives_a_restart(fake_model, monkeypatch):
    from app import model

    monkeypatch.setattr(config, "MODEL_DAILY_CALL_CAP", 2)
    model.ask("hello", "waiting")
    db.create_tables()  # the app starts again

    assert [model.ask("hello", "waiting").outcome for _ in range(2)] == ["ok", "cap"]


def test_a_chat_from_before_the_upgrade_has_had_no_reminder_and_gets_one(tmp_path, monkeypatch):
    an_old_database(tmp_path, monkeypatch)
    db.create_tables()
    an_hour_ago = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    with db.transaction() as connection:
        before = connection.execute("SELECT reminded_at, promised_at FROM conversations WHERE id = 'waiting'").fetchone()
        connection.execute("UPDATE conversations SET updated_at = ?", (an_hour_ago,))
    assert (before["reminded_at"], before["promised_at"]) == (None, None)
    assert conversation._load("waiting").promised_at is None

    conversation.follow_up()

    assert [event["kind"] for event in events.timeline("tenant", "NDR-2")] == ["reminder"]
    assert events.timeline("tenant", "NDR-1") == []  # the chat that had closed is left alone


def test_a_chat_from_before_the_upgrade_is_with_the_assistant_and_shows_in_the_console(tmp_path, monkeypatch):
    an_old_database(tmp_path, monkeypatch)
    db.create_tables()

    chats, total = desk.chats("tenant")

    assert conversation._load("waiting").taken_over_by is None
    assert ({chat["id"] for chat in chats}, total) == ({"booked", "waiting"}, 2)
    assert {chat["reason_code"] for chat in chats} == {None}  # nothing was kept then about why a delivery failed
    assert conversation.take_over("waiting", "tenant", "desk@dellivery.example") == "done"


def test_the_upgrade_adds_what_signing_in_needs(tmp_path, monkeypatch):
    an_old_database(tmp_path, monkeypatch)
    db.create_tables()

    assert sessions.who(sessions.begin("desk@dellivery.example")) == "desk@dellivery.example"
