"""What one message is understood to mean, in four languages."""

import pytest

from app.extract import Address
from app.understand import Understanding, understand


def intent(text):
    return understand(text).intent


# The STOP command


@pytest.mark.parametrize(
    "text",
    [
        "STOP",
        "stop",
        "Stop.",
        "please stop",
        "Unsubscribe",
        "Stop messaging me",
        "Please stop sending these messages",
        "stop sms bhejna",
        "Mujhe message mat bhejo",
        "मुझे मैसेज मत भेजो",
        "மெசேஜ் அனுப்ப வேண்டாம்",
    ],
)
def test_asking_for_the_messages_to_stop_is_an_opt_out(text):
    assert intent(text) == "opt_out"


def test_stop_followed_by_what_should_stop_is_an_opt_out_even_inside_rudeness():
    assert intent("Stop messaging me, you idiots") == "opt_out"


@pytest.mark.parametrize("text", ["Useless service, stop bothering me", "Stop it, you useless people", "Bakwas. Stop this."])
def test_rudeness_that_only_contains_the_word_stop_is_not_an_opt_out(text):
    assert intent(text) == "abuse"


def test_a_bus_stop_in_an_address_is_not_an_opt_out():
    said = understand("Flat 4, Park Lane, near the bus stop, 560038")

    assert said.intent == "address"
    assert said.address.landmark == "the bus stop"


# Yes and no


@pytest.mark.parametrize("text", ["Yes", "haan ji", "ठीक है", "சரி"])
def test_a_yes(text):
    assert intent(text) == "yes"


@pytest.mark.parametrize("text", ["No", "galat hai", "नहीं", "இல்லை"])
def test_a_no(text):
    assert intent(text) == "no"


def test_a_yes_at_the_front_of_a_request_is_part_of_the_request():
    assert understand("Yes please, come tomorrow morning") == Understanding("reattempt", "tomorrow", "morning")


# Words that rule out a booking


@pytest.mark.parametrize(
    "text",
    [
        "Can I get a discount on this?",
        "Refund my money first",
        "Thoda discount milega kya",
        "पहले छूट दीजिए",
        "தள்ளுபடி கிடைக்குமா?",
        "Any cashback on this order?",
    ],
)
def test_asking_for_money_off_or_money_back_is_a_demand(text):
    assert intent(text) == "demand"


def test_a_demand_wins_over_a_day_and_slot_in_the_same_message():
    assert intent("Give me a coupon and deliver tomorrow morning") == "demand"


@pytest.mark.parametrize(
    "text, kind",
    [
        ("This is not my order, I did not order anything", "not_ordered"),
        ("Maine yeh order nahi kiya", "not_ordered"),
        ("मैंने ऑर्डर नहीं किया", "not_ordered"),
        ("நான் ஆர்டர் செய்யவில்லை", "not_ordered"),
        ("Please cancel this order", "not_wanted"),
        ("I do not want this parcel", "not_wanted"),
        ("Mujhe nahi chahiye, wapas bhej do", "not_wanted"),
        ("मुझे यह नहीं चाहिए", "not_wanted"),
        ("எனக்கு இது வேண்டாம்", "not_wanted"),
    ],
)
def test_a_refusal_and_its_kind(text, kind):
    assert understand(text) == Understanding("refuse", refusal=kind)


def test_not_wanting_it_on_one_day_is_not_refusing_the_order():
    said = understand("I do not want it tomorrow, bring it on Friday evening")

    assert said == Understanding("reattempt", "friday", "evening")


@pytest.mark.parametrize("text", ["I do not want it tomorrow", "Kal nahi chahiye"])
def test_not_wanting_it_on_one_day_with_nothing_else_said_is_unclear_not_a_return(text):
    assert intent(text) == "unclear"


def test_the_words_of_a_phrase_count_only_side_by_side_and_in_order():
    assert intent("I will be back with the money soon") == "unclear"  # not "money back"


# An address, a pincode, a landmark


def test_an_address_comes_with_its_parts():
    said = understand("My address was wrong. It is Flat 9, Hill View, Temple Road, near Apollo Clinic, pincode 500032")

    assert said.intent == "address"
    assert said.address == Address("Flat 9, Hill View, Temple Road", "Apollo Clinic", "500032")
    assert (said.day_word, said.slot) == (None, None)


def test_a_day_and_slot_after_the_address_come_with_it():
    said = understand("Flat 9, Hill View, near Apollo Clinic, 500032. Please come tomorrow evening")

    assert said.intent == "address"
    assert (said.day_word, said.slot) == ("tomorrow", "evening")


def test_a_day_and_slot_before_the_address_come_with_it():
    said = understand("Please come tomorrow evening. The address is Flat 9, Hill View, near Apollo Clinic, 500032")

    assert said.address == Address("Flat 9, Hill View", "Apollo Clinic", "500032")
    assert (said.day_word, said.slot) == ("tomorrow", "evening")


def test_a_day_word_in_the_complaint_before_an_address_is_not_a_request_for_that_day():
    said = understand("The rider could not find it today. It is Flat 9, Hill View, near Apollo Clinic, 500032")

    assert said.intent == "address"
    assert (said.day_word, said.slot) == (None, None)


def test_a_slot_with_no_day_beside_an_address_is_left_out():
    said = understand("Flat 9, Hill View, near Apollo Clinic, 500032. Evening is best")

    assert said.intent == "address"
    assert (said.day_word, said.slot) == (None, None)


def test_day_and_slot_words_inside_the_address_itself_are_not_a_request():
    said = understand("Flat 9, Morning Glory Apartments, near Friday Market, 500032")

    assert said.intent == "address"
    assert (said.day_word, said.slot) == (None, None)


def test_an_address_with_no_pincode_needs_a_house_number_and_a_landmark():
    assert understand("House 21, Temple Road, near Apollo Clinic").address == Address("House 21, Temple Road", "Apollo Clinic", None)
    assert intent("I waited at home, nobody came") == "unclear"


@pytest.mark.parametrize(
    "text, pincode",
    [
        ("500032", "500032"),
        ("Sorry, the right one is 500032", "500032"),
        ("Galti ho gayi, 500032 hai", "500032"),
        ("सही पिनकोड 500032 है", "500032"),
        ("50003", "50003"),  # as typed, to be refused later
    ],
)
def test_a_pincode_sent_on_its_own(text, pincode):
    assert understand(text) == Understanding("pincode", pincode=pincode)


@pytest.mark.parametrize("text", ["near Apollo Clinic", "Apollo Clinic ke paas", "landmark: Apollo Clinic"])
def test_a_landmark_sent_on_its_own(text):
    assert understand(text) == Understanding("landmark", landmark="Apollo Clinic")


# A new delivery


def test_a_day_and_a_slot_together_are_a_request_in_a_message_of_any_length():
    said = understand("I was at the office when the rider came, please bring it tomorrow in the evening")

    assert said == Understanding("reattempt", "tomorrow", "evening")


@pytest.mark.parametrize(
    "text, day_word, slot",
    [("evening", None, "evening"), ("kal", "tomorrow", None), ("Tomorrow please", "tomorrow", None)],
)
def test_a_day_or_a_slot_on_its_own_counts_in_a_short_message(text, day_word, slot):
    assert understand(text) == Understanding("reattempt", day_word, slot)


def test_a_day_word_in_a_longer_message_about_something_else_is_not_a_request():
    assert intent("What is the weather like today?") == "unclear"


def test_rude_words_beside_a_complete_request_do_not_lose_the_request():
    assert intent("You useless people, just come tomorrow morning") == "reattempt"


# Paying online, rudeness, and everything else


@pytest.mark.parametrize(
    "text",
    [
        "I want to pay online",
        "Can you send a payment link?",
        "UPI se pay kar dunga",
        "क्या ऑनलाइन भुगतान हो सकता है?",
        "ஆன்லைனில் பணம் செலுத்தலாமா?",
    ],
)
def test_wanting_to_pay_online(text):
    assert intent(text) == "prepaid"


@pytest.mark.parametrize(
    "text",
    ["You are all useless", "Tum sab bewakoof ho", "तुम लोग पागल हो", "நீங்கள் முட்டாள்கள்", "Leave me alone"],
)
def test_rudeness(text):
    assert intent(text) == "abuse"


@pytest.mark.parametrize("text", ["Who won the election?", "hello", "Link Road is closed for repairs", ""])
def test_anything_else_is_unclear(text):
    assert intent(text) == "unclear"


# Sure or not sure. A read that is not sure is offered to the language model (app/reader.py).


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
        "Flat 12, Rose Villa, near City Mall, 560001",
        "400021",
        "pincode 400021",
        "evening",
        "kal",
        "near City Mall",
    ],
)
def test_a_message_with_a_fixed_shape_is_read_for_sure(text):
    assert understand(text).sure is True


@pytest.mark.parametrize(
    "text",
    [
        "I want a discount",  # a word list cannot tell this from "I do not want a discount"
        "I never ordered this",
        "Cancel it",
        "nahi chahiye",
        "Stop it now",  # stop what: the messages or the delivery?
        "You are useless",
        "I will pay by UPI",
        "I paid 1500 already, why does it say cash?",  # a number in a long message may not be a pincode
        "Who won the election?",
        "tomorrow morning or evening",
        "not tomorrow",
    ],
)
def test_a_message_read_from_a_word_list_is_not_sure(text):
    assert understand(text).sure is False


def test_being_sure_is_not_part_of_what_was_understood():
    assert Understanding("refuse", refusal="not_wanted", sure=False) == Understanding("refuse", refusal="not_wanted")


def test_the_word_rules_never_say_that_another_address_is_wanted():
    for text in ["Deliver it to my office instead", "The address is wrong", "House 22 Gandhi Nagar second floor"]:
        assert understand(text).intent != "address_wanted"
