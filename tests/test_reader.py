"""Who reads a message: the word rules, the model, or the rules because the model is down."""

import pytest

from app import config, reader
from app.conversation import Conversation
from app.understand import Understanding
from tests.fake_model import answer


def chat(**changes) -> Conversation:
    details = {"names": ["Asha Rao"], "places": ["12 Lake Road", "Mumbai"], **changes}
    return Conversation(id="c1", tenant="t1", ndr_id="NDR-1", awb="AWB1", **details)


# Fixed shapes are read by the rules alone


@pytest.mark.parametrize(
    "text",
    [
        "STOP",
        "Stop messaging me",
        "yes",
        "Haan sahi hai",
        "no",
        "tomorrow evening",
        "kal subah aana",
        "Not today. Come on Friday morning.",
        "Flat 9, Hill View, Temple Road, near Apollo Clinic, pincode 500032",
        "400021",
        "pincode 400021",
        "evening",
        "kal",
        "near City Mall",
    ],
)
def test_a_message_with_a_fixed_shape_never_goes_to_the_model(fake_model, text):
    reading = reader.read(text, chat())

    assert reading.path == "rule"
    assert reading.call is None
    assert fake_model.prompts == []


# The rest goes to the model


@pytest.mark.parametrize(
    "text",
    [
        "I want a discount on this",  # a word that rules out a booking
        "Cancel it",
        "nahi chahiye",
        "Stop it now",  # may or may not be the STOP command
        "You are useless",
        "I will pay by UPI",
        "tomorrow morning or evening",  # two slots
        "not tomorrow",  # a day that is ruled out
        "Who won the election?",
        "I paid 1500 already, why does it say cash?",
    ],
)
def test_anything_else_is_read_by_the_model(fake_model, text):
    fake_model.says(answer("off_topic"))

    reading = reader.read(text, chat())

    assert reading.path == "model"
    assert reading.said.intent == "off_topic"
    assert reading.call.outcome == "ok"
    assert len(fake_model.prompts) == 1


def test_the_models_day_word_and_slot_are_taken_as_read(fake_model):
    fake_model.says(answer("reattempt", "day_after", "evening"))

    reading = reader.read("kal nahi parso shaam ko aana", chat())

    assert reading.said == Understanding("reattempt", "day_after", "evening")


def test_the_model_sees_the_message_only_after_masking(fake_model):
    reader.read("Asha here from Lake Road, call 98765 43210, I want my money back", chat())

    sent = fake_model.messages[0]
    assert "[name] here from [address] [address], call [phone], I want my money back" in sent
    assert "Asha" not in sent and "98765" not in sent and "Lake" not in sent


def test_an_address_typed_earlier_in_this_chat_is_masked_too(fake_model):
    typed_earlier = chat(places=["12 Lake Road", "Mumbai", "Flat 9, Hill View, Temple Road", "Apollo Clinic"])

    reader.read("Is Hill View okay for you people or not", typed_earlier)

    assert "Is [address] okay for you people or not" in fake_model.messages[0]


def test_the_model_is_told_what_the_assistant_is_waiting_for_and_nothing_personal(fake_model):
    reader.read("hmm theek", chat())
    waiting = chat(state="awaiting_confirmation", proposal="address", line1="Flat 9, Hill View", pincode="500032")
    reader.read("hmm theek", waiting)

    open_chat, read_back = fake_model.messages
    assert open_chat != read_back
    assert "address" in read_back and "yes or no" in read_back
    assert "Hill View" not in read_back and "500032" not in read_back


# When the model cannot be used


@pytest.mark.parametrize("failure", ["timeout", "refusal", "http_500", "no_connection"])
def test_if_the_model_fails_the_word_rules_decide(fake_model, failure):
    fake_model.fails_with = failure

    reading = reader.read("I want a discount on this", chat())

    assert (reading.path, reading.said.intent) == ("degraded", "demand")
    assert reading.call.outcome == failure


def test_if_the_models_answer_is_not_valid_the_word_rules_decide(fake_model):
    fake_model.says("Sure! I think they want a refund.")

    reading = reader.read("Cancel it", chat())

    assert (reading.path, reading.said.intent, reading.call.outcome) == ("degraded", "refuse", "invalid")


def test_with_no_key_the_word_rules_decide(fake_model, monkeypatch):
    monkeypatch.setattr(config, "MODEL_API_KEY", "")

    reading = reader.read("I will pay by UPI", chat())

    assert (reading.path, reading.said.intent, reading.call.outcome) == ("degraded", "prepaid", "off")
    assert fake_model.prompts == []


def test_at_the_daily_cap_the_word_rules_decide(fake_model, monkeypatch):
    monkeypatch.setattr(config, "MODEL_DAILY_CALL_CAP", 0)

    reading = reader.read("Who won the election?", chat())

    assert (reading.path, reading.said.intent, reading.call.outcome) == ("degraded", "unclear", "cap")


# An address never goes to the model


@pytest.mark.parametrize(
    "text",
    [
        "House 22 Gandhi Nagar second floor",
        "Flat 4B, Sunrise Apartments, MG Road",
        "मकान 12, गली 3, शांति नगर",
        "எண் 7, காந்தி தெரு, அண்ணா நகர்",
    ],
)
def test_an_address_the_rules_cannot_read_is_asked_for_again_and_never_sent(fake_model, text):
    reading = reader.read(text, chat())

    assert reading.path == "rule"
    assert reading.said == Understanding("address_wanted", unreadable=True)
    assert fake_model.prompts == []


def test_an_address_beside_a_word_the_rules_know_is_read_by_the_rules_and_never_sent(fake_model):
    reading = reader.read("Cancel it. I have moved to Flat 4B, Sunrise Apartments", chat())

    assert (reading.path, reading.said.intent) == ("rule", "refuse")
    assert fake_model.prompts == []


# The model's answer is checked before it is used


def test_a_yes_from_the_model_is_not_taken_when_the_message_has_a_price_demand_in_it(fake_model):
    fake_model.says(answer("yes"))

    reading = reader.read("Yes if you give me a discount", chat(state="awaiting_confirmation", proposal="reattempt"))

    assert reading.said.intent == "demand"


def test_a_yes_from_the_model_is_not_taken_when_the_message_has_a_not_in_it(fake_model):
    fake_model.says(answer("yes"))

    reading = reader.read("haan par kal nahi", chat(state="awaiting_confirmation", proposal="reattempt"))

    assert reading.said.intent == "unclear"


def test_a_plain_yes_in_other_words_is_taken(fake_model):
    fake_model.says(answer("yes"))

    reading = reader.read("haan bhai kar do", chat(state="awaiting_confirmation", proposal="reattempt"))

    assert (reading.path, reading.said.intent) == ("model", "yes")


def test_an_opt_out_from_the_model_needs_a_stop_or_a_not_word_in_the_message(fake_model):
    fake_model.says(answer("opt_out"), answer("opt_out"))

    made_up = reader.read("I will be at home all week", chat())
    real = reader.read("Do not contact me again", chat())

    assert made_up.said.intent == "unclear"
    assert real.said.intent == "opt_out"


def test_a_refusal_with_no_reason_given_is_taken_as_not_wanted(fake_model):
    fake_model.says(answer("refuse"))

    assert reader.read("Just take the thing away", chat()).said == Understanding("refuse", refusal="not_wanted")


def test_wanting_another_address_becomes_a_request_for_it_and_keeps_the_day(fake_model):
    fake_model.says(answer("change_address", "tomorrow", "evening"))

    reading = reader.read("Bring it to my office instead, tomorrow after 6", chat())

    assert reading.said == Understanding("address_wanted", "tomorrow", "evening")
    assert reading.said.unreadable is False


def test_a_day_is_only_kept_for_a_delivery_request(fake_model):
    fake_model.says(answer("prepaid", "tomorrow", "evening"))

    assert reader.read("I will pay by UPI then", chat()).said == Understanding("prepaid")


# States where the model is not needed


@pytest.mark.parametrize("state", ["closed", "opted_out"])
def test_once_a_chat_is_over_the_model_is_not_asked(fake_model, state):
    reading = reader.read("Who won the election?", chat(state=state, proposal="reattempt"))

    assert reading.path == "rule"
    assert fake_model.prompts == []


def test_a_pincode_for_the_address_this_chat_holds_is_read_by_the_rules(fake_model):
    waiting = chat(state="awaiting_pincode", line1="Flat 9, Hill View")

    reading = reader.read("oh sorry the right one for my area is 500032 I think", waiting)

    assert (reading.path, reading.said.intent, reading.said.pincode) == ("rule", "pincode", "500032")
    assert fake_model.prompts == []
