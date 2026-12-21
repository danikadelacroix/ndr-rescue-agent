from datetime import date

from app.conversation import Conversation, find_day_and_slot, handle_message, idempotency_key, normalise


def test_normalise_drops_case_and_punctuation():
    assert normalise("Yes, correct!") == "yes correct"


def test_one_day_and_one_slot_are_found():
    assert find_day_and_slot("please come tomorrow evening") == (1, "evening")


def test_day_after_tomorrow_is_not_read_as_tomorrow():
    assert find_day_and_slot("day after tomorrow morning works") == (2, "morning")


def test_two_days_or_two_slots_are_not_accepted():
    assert find_day_and_slot("today morning or tomorrow morning") is None
    assert find_day_and_slot("tomorrow morning or evening") is None


def test_a_day_without_a_slot_is_not_accepted():
    assert find_day_and_slot("tomorrow") is None


def test_read_back_uses_the_date_it_is_given():
    conversation = Conversation(id="c1", awb="AWB1", ndr_id="NDR1", tms=None)

    replies = handle_message(conversation, "tomorrow evening", today=date(2026, 12, 22))

    assert "Wednesday, 23 Dec" in replies[0]
    assert conversation.proposed_date == date(2026, 12, 23)


def test_same_inputs_give_the_same_key():
    payload = {"date": "2026-12-23", "slot": "evening"}

    assert idempotency_key("NDR1", "reattempt", payload) == idempotency_key("NDR1", "reattempt", payload)


def test_a_changed_slot_gives_a_new_key():
    evening = idempotency_key("NDR1", "reattempt", {"date": "2026-12-23", "slot": "evening"})
    morning = idempotency_key("NDR1", "reattempt", {"date": "2026-12-23", "slot": "morning"})

    assert evening != morning
