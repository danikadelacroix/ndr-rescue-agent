"""The state table: what the assistant does next, given the chat's state and what the customer said."""

import pytest

from app import conversation
from app.policy import STATES, TABLE, next_step
from app.understand import INTENTS

GOING = ("open", "awaiting_confirmation", "awaiting_pincode")  # the chat is not over


def test_the_table_has_a_row_for_everything_a_customer_can_say():
    assert set(TABLE) == set(INTENTS)


def test_every_row_has_one_step_for_each_state():
    for intent, row in TABLE.items():
        assert len(row) == len(STATES), intent


def test_every_step_in_the_table_is_something_the_assistant_can_do():
    steps = {step for row in TABLE.values() for step in row}

    assert steps == set(conversation.STEPS)


# The rules that must never bend


@pytest.mark.parametrize("intent", INTENTS)
def test_after_an_opt_out_nothing_is_ever_said_again(intent):
    assert next_step("opted_out", intent) == "stay_silent"


@pytest.mark.parametrize("intent", [intent for intent in INTENTS if intent != "opt_out"])
def test_a_closed_chat_only_states_what_was_done(intent):
    assert next_step("closed", intent) == "say_status"


@pytest.mark.parametrize("state", [state for state in STATES if state != "opted_out"])
def test_stop_is_obeyed_in_every_state_even_after_the_chat_has_closed(state):
    assert next_step(state, "opt_out") == "opt_out"


def test_a_yes_carries_something_out_only_when_a_read_back_is_waiting_for_it():
    assert next_step("awaiting_confirmation", "yes") == "confirm"

    for state in STATES:
        for intent in INTENTS:
            if (state, intent) != ("awaiting_confirmation", "yes"):
                assert next_step(state, intent) != "confirm", (state, intent)


def test_a_bare_yes_with_nothing_to_confirm_gets_asked_for_a_day_and_slot():
    assert next_step("open", "yes") == "ask_day_and_slot"


def test_a_no_to_a_read_back_starts_again():
    assert next_step("awaiting_confirmation", "no") == "start_again"


# The same in every state where the chat is still going


@pytest.mark.parametrize("state", GOING)
@pytest.mark.parametrize(
    "intent, step",
    [
        ("reattempt", "collect"),
        ("address", "collect"),
        ("prepaid", "offer_prepaid"),
        ("refuse", "offer_return"),
        ("demand", "decline_demand"),
        ("abuse", "close_politely"),
    ],
)
def test_a_new_request_is_taken_up_whatever_was_pending(state, intent, step):
    assert next_step(state, intent) == step


@pytest.mark.parametrize("intent", ["pincode", "landmark"])
def test_a_pincode_or_landmark_on_its_own_counts_only_once_an_address_is_in_play(intent):
    assert next_step("open", intent) == "help"
    assert next_step("awaiting_confirmation", intent) == "collect"
    assert next_step("awaiting_pincode", intent) == "collect"


# What an unclear message gets depends on what the chat is waiting for


@pytest.mark.parametrize("intent", ["unclear", "off_topic"])
def test_an_unclear_or_off_topic_message_gets_the_question_that_is_still_open(intent):
    assert next_step("awaiting_confirmation", intent) == "ask_yes_or_no"
    assert next_step("awaiting_pincode", intent) == "ask_for_pincode"


def test_with_nothing_pending_an_unclear_message_gets_help_and_an_off_topic_one_is_steered_back():
    assert next_step("open", "unclear") == "help"
    assert next_step("open", "off_topic") == "steer_back"


def test_while_a_pincode_is_awaited_a_yes_or_no_gets_asked_for_the_pincode_again():
    assert next_step("awaiting_pincode", "yes") == "ask_for_pincode"
    assert next_step("awaiting_pincode", "no") == "ask_for_pincode"


# Wanting another address without sending one that can be read


def test_wanting_another_address_is_asked_for_it_until_the_chat_is_over():
    assert [next_step(state, "address_wanted") for state in STATES] == [
        "ask_for_address",
        "ask_for_address",
        "ask_for_address",
        "say_status",
        "stay_silent",
    ]
