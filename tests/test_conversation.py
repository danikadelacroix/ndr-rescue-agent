"""How a conversation answers: what it reads back, what it asks, and what it books.

Every test starts on Wednesday 23 Dec 2026 at 10:00 in India unless it moves the clock.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from app import background, config, conversation, events, replies, understand
from app.conversation import handle_message
from app.tms import MAX_ATTEMPTS, tenant_of
from tests.fake_model import answer
from tests.fake_tms import GOOD_KEY
from tests.threads import at_the_same_moment
from tests.times import FRI, MON, NEXT_MON, SAT, SUN, THU, TUE, WED, at


@pytest.fixture
def chat(fake_tms):
    """A new conversation about the failed delivery AWB1."""
    conversation_id, _ = conversation.start(fake_tms.ndrs["AWB1"], GOOD_KEY)
    return conversation_id


def say(chat, text, now=None):
    return handle_message(chat, text, now)[0]


def english(situation, **blanks):
    return replies.say("en", situation, **blanks)


def chat_in(fake_tms, language, awb="AWB-L", reason_code="CUSTOMER_NOT_REACHABLE"):
    """A new conversation about an order whose customer is recorded as using this language."""
    conversation_id, _ = conversation.start(fake_tms.add_ndr(awb, language=language, reason_code=reason_code), GOOD_KEY)
    return conversation_id


def in_hindi_script(text):
    return any("\u0900" <= char <= "\u097f" for char in text)


def in_tamil_script(text):
    return any("\u0b80" <= char <= "\u0bff" for char in text)


def booked(fake_tms, awb="AWB1"):
    return fake_tms.shipments[awb]["next_attempt"]


def chat_row(chat):
    return conversation._load(chat)


def written(fake_tms):
    """The events our writes have added to the shipment's timeline, in order."""
    return [entry["event"] for entry in fake_tms.shipments["AWB1"]["timeline"][1:]]


ADDRESS = "My address was wrong. It is Flat 9, Hill View, Temple Road, near Apollo Clinic, pincode 500032"
ADDRESS_READ_BACK = (
    "To confirm, the new address is: Flat 9, Hill View, Temple Road, landmark Apollo Clinic, pincode 500032. "
    "Is this correct?"
)


# Reading back


def test_the_read_back_names_the_weekday_and_the_date(chat):
    reply = say(chat, "tomorrow evening")

    assert reply == "To confirm: we will deliver on Thursday, 24 Dec in the evening. Is this correct?"


def test_the_date_is_counted_from_the_moment_the_message_arrived(chat):
    assert "Tuesday, 22 Dec" in say(chat, "tomorrow evening", now=at(MON, 10))


def test_today_is_the_date_in_india_not_the_date_in_utc(chat):
    # 20:00 on Wednesday in UTC is already 01:30 on Thursday in India, so tomorrow is Friday.
    late_wednesday_in_utc = datetime(2026, 12, 23, 20, 0, tzinfo=timezone.utc)

    assert "Friday, 25 Dec" in say(chat, "tomorrow evening", now=late_wednesday_in_utc)


@pytest.mark.parametrize(
    "request_text, yes_text, day, slot",
    [
        ("Please come tomorrow evening", "Yes, correct", THU, "evening"),
        ("Phone silent pe tha. parso subah bhej do", "Haan sahi hai", FRI, "morning"),
        ("कल दोपहर को भेज दीजिए।", "हाँ, सही है", THU, "afternoon"),
        ("நாளை மறுநாள் மாலை வாருங்கள்.", "ஆம், சரி", FRI, "evening"),
    ],
)
def test_a_request_and_a_yes_book_the_delivery_in_four_languages(fake_tms, chat, request_text, yes_text, day, slot):
    say(chat, request_text)
    assert booked(fake_tms) is None  # nothing is written before the yes

    say(chat, yes_text)

    assert booked(fake_tms) == {"date": day.isoformat(), "slot": slot}


# The language of the replies


@pytest.mark.parametrize(
    "language, greeting",
    [("en", "Hi Asha"), ("hinglish", "Namaste Asha"), ("hi", "नमस्ते Asha"), ("ta", "வணக்கம் Asha")],
)
def test_a_chat_opens_in_the_language_on_the_order(fake_tms, language, greeting):
    _, messages = conversation.start(fake_tms.add_ndr("AWB-L", language=language), GOOD_KEY)

    assert messages[0].startswith(greeting)
    assert messages[0].endswith(replies.STOP_LINE[language])


def test_with_no_language_on_the_order_a_chat_opens_in_the_citys_usual_language(fake_tms):
    in_mumbai = fake_tms.add_ndr("AWB-L", language=None)
    elsewhere = fake_tms.add_ndr("AWB-M", language=None)
    elsewhere["address"]["city"] = "Shillong"

    assert in_hindi_script(conversation.start(in_mumbai, GOOD_KEY)[1][0])
    assert conversation.start(elsewhere, GOOD_KEY)[1][0].startswith("Hi Asha")


@pytest.mark.parametrize(
    "reason_code, words",
    [
        ("CUSTOMER_NOT_REACHABLE", "could not reach you"),
        ("ADDRESS_ISSUE", "could not find the address"),
        ("FUTURE_DELIVERY_REQUESTED", "another day suits you better"),
        ("CUSTOMER_REFUSED", "reply CANCEL"),
        ("COD_NOT_READY", "reply PAY ONLINE"),
    ],
)
def test_the_opening_message_fits_the_reason_the_delivery_failed(fake_tms, reason_code, words):
    _, messages = conversation.start(fake_tms.add_ndr("AWB-L", reason_code=reason_code), GOOD_KEY)

    assert words in messages[0]
    assert "Wakefit" in messages[0] and "Kurta" in messages[0]


def test_a_reason_we_have_never_seen_still_gets_an_opening_message(fake_tms):
    _, messages = conversation.start(fake_tms.add_ndr("AWB-L", reason_code="WEATHER_DELAY"), GOOD_KEY)

    assert "We could not deliver your order (Kurta) today." in messages[0]


def test_the_commands_the_opening_messages_offer_do_what_they_say(fake_tms):
    refused = chat_in(fake_tms, "en", "AWB-L", "CUSTOMER_REFUSED")
    no_cash = chat_in(fake_tms, "en", "AWB-M", "COD_NOT_READY")

    assert say(refused, "CANCEL") == "To confirm: we will cancel the delivery and return the parcel. Is this correct?"
    assert say(no_cash, "PAY ONLINE").startswith("To confirm: we will switch this order to online payment")


@pytest.mark.parametrize(
    "request_text, yes_text, read_back, done",
    [
        (
            "Kal shaam ko bhej do",
            "Haan sahi hai",
            "Confirm kar lete hain: hum aapka order Thursday, 24 Dec, shaam ko deliver karenge. Kya yeh sahi hai?",
            "Ho gaya. Aapka order Thursday, 24 Dec, shaam ko deliver hoga. Dhanyavaad.",
        ),
        (
            "कल शाम को भेज दीजिए",
            "हाँ, सही है",
            "पुष्टि के लिए: हम आपका ऑर्डर गुरुवार, 24 दिसंबर, शाम को पहुँचाएँगे। क्या यह सही है?",
            "हो गया। आपका ऑर्डर गुरुवार, 24 दिसंबर, शाम को पहुँचाया जाएगा। धन्यवाद।",
        ),
        (
            "நாளை மாலை வாருங்கள்",
            "ஆம், சரி",
            "உறுதிப்படுத்த: உங்கள் ஆர்டரை வியாழக்கிழமை, 24 டிசம்பர் அன்று மாலையில் டெலிவரி செய்வோம். இது சரியா?",
            "முடிந்தது. உங்கள் ஆர்டர் வியாழக்கிழமை, 24 டிசம்பர் அன்று மாலையில் டெலிவரி செய்யப்படும். நன்றி.",
        ),
    ],
)
def test_the_reply_is_in_the_language_the_customer_writes_in(fake_tms, chat, request_text, yes_text, read_back, done):
    """The order says English. The customer writes in another language, and that is the one we answer in."""
    assert say(chat, request_text) == read_back
    assert say(chat, yes_text) == done
    assert booked(fake_tms) == {"date": THU.isoformat(), "slot": "evening"}


def test_a_customer_who_writes_english_is_answered_in_english_whatever_the_order_says(fake_tms):
    chat = chat_in(fake_tms, "hi")

    assert say(chat, "Please come tomorrow evening") == (
        "To confirm: we will deliver on Thursday, 24 Dec in the evening. Is this correct?"
    )


def test_the_language_can_change_in_the_middle_of_a_chat(chat):
    assert say(chat, "tomorrow evening please").startswith("To confirm:")

    assert say(chat, "नहीं") == replies.say("hi", "ask_what_to_change")
    assert say(chat, "Kal subah theek rahega").startswith("Confirm kar lete hain:")


@pytest.mark.parametrize("language", ["hinglish", "hi", "ta"])
@pytest.mark.parametrize("text", ["STOP", "560001", "?", "Yes"])
def test_a_message_that_shows_no_language_is_answered_in_the_chats_language(fake_tms, language, text):
    chat = chat_in(fake_tms, language)

    reply = say(chat, text)

    assert in_hindi_script(reply) == (language == "hi")
    assert in_tamil_script(reply) == (language == "ta")
    assert reply in {replies.say(language, name) for name in ("opted_out", "help", "ask_day_and_slot")}


def test_an_address_typed_in_roman_letters_is_read_back_as_typed_inside_a_tamil_reply(fake_tms):
    chat = chat_in(fake_tms, "ta")

    reply = say(chat, "Flat 9, Hill View, Temple Road, near Apollo Clinic, 500032")

    assert reply == (
        "உறுதிப்படுத்த, புதிய முகவரி: Flat 9, Hill View, Temple Road, லேண்ட்மார்க் Apollo Clinic, பின்கோடு 500032. இது சரியா?"
    )


def test_a_wrong_pincode_is_explained_in_the_customers_language(fake_tms):
    chat = chat_in(fake_tms, "hi")

    reply = say(chat, "पता गलत है। Flat 9, Hill View, Temple Road, Apollo Clinic के पास, पिनकोड 50003")

    assert reply == replies.say("hi", "pincode_not_six_digits", pincode="50003")
    assert say(chat, "500032").endswith("क्या यह सही है?")  # a pincode alone keeps the chat in Hindi


def test_the_language_of_a_chat_is_saved_with_it(fake_tms, chat):
    say(chat, "நாளை மாலை வாருங்கள்")

    assert chat_row(chat).language == "ta"
    assert chat_row(chat_in(fake_tms, "hinglish")).language == "hinglish"


def test_after_the_chat_closes_the_status_is_given_in_the_language_asked_in(fake_tms, chat):
    say(chat, "tomorrow evening")
    say(chat, "yes")

    assert say(chat, "मेरा ऑर्डर कब आएगा?") == "आपकी डिलीवरी पहले से बुक है: गुरुवार, 24 दिसंबर, शाम को।"


@pytest.mark.parametrize("language", ["hinglish", "hi", "ta"])
def test_money_off_is_refused_in_every_language_and_nothing_is_written(fake_tms, language):
    chat = chat_in(fake_tms, language)
    asks = {"hinglish": "Discount milega to hi lunga", "hi": "छूट मिलेगी तो ही लूँगा", "ta": "தள்ளுபடி கொடுத்தால் மட்டுமே வாங்குவேன்"}

    assert say(chat, asks[language]) == replies.say(language, "no_price_change")
    assert fake_tms.shipments["AWB-L"]["timeline"][1:] == []


# Days and slots that cannot be booked


@pytest.mark.parametrize("today, request_text", [(FRI, "day after tomorrow morning"), (SAT, "tomorrow morning")])
def test_a_sunday_is_never_booked_and_monday_is_offered_instead(fake_tms, fake_clock, chat, today, request_text):
    fake_clock.ist = at(today, 10)

    reply = say(chat, request_text)
    assert reply == (
        "We do not deliver on Sundays. To confirm: we will deliver on Monday, 28 Dec in the morning. Is this correct?"
    )
    assert booked(fake_tms) is None

    say(chat, "yes")
    assert booked(fake_tms) == {"date": NEXT_MON.isoformat(), "slot": "morning"}


def test_when_monday_is_too_far_ahead_saturday_is_offered_for_a_sunday(fake_clock, chat):
    fake_clock.ist = at(THU, 10)

    reply = say(chat, "sunday afternoon")

    assert "Sundays" in reply
    assert "Saturday, 26 Dec in the afternoon" in reply


def test_more_than_three_days_ahead_gets_the_last_day_that_can_be_booked(fake_tms, chat):
    reply = say(chat, "monday morning")
    assert "three days ahead" in reply
    assert "Saturday, 26 Dec in the morning" in reply

    say(chat, "yes")
    assert booked(fake_tms) == {"date": SAT.isoformat(), "slot": "morning"}


def test_a_slot_that_is_already_over_today_gets_the_next_one(fake_tms, fake_clock, chat):
    fake_clock.ist = at(WED, 13)

    reply = say(chat, "today morning")
    assert "already passed" in reply
    assert "Wednesday, 23 Dec in the afternoon" in reply

    say(chat, "yes")
    assert booked(fake_tms) == {"date": WED.isoformat(), "slot": "afternoon"}


def test_a_yes_that_comes_after_the_slot_is_over_is_not_booked_as_it_stood(fake_tms, fake_clock, chat):
    fake_clock.ist = at(WED, 19, 50)
    assert "Wednesday, 23 Dec in the evening" in say(chat, "today evening")

    fake_clock.ist = at(WED, 20, 10)  # the evening slot has just ended
    reply = say(chat, "yes")
    assert "already passed" in reply
    assert "Thursday, 24 Dec in the morning" in reply
    assert booked(fake_tms) is None

    say(chat, "yes")
    assert booked(fake_tms) == {"date": THU.isoformat(), "slot": "morning"}
    assert len(fake_tms.write_keys) == 1


def test_a_yes_that_comes_days_later_is_not_booked_for_a_day_that_has_gone(fake_tms, fake_clock, chat):
    say(chat, "today evening")

    fake_clock.ist = at(FRI, 10)
    reply = say(chat, "yes")

    assert "That day has passed" in reply
    assert "Friday, 25 Dec in the evening" in reply
    assert booked(fake_tms) is None


def test_on_every_day_of_the_week_what_gets_booked_is_a_day_the_tms_takes(fake_tms, fake_clock):
    """The pretend TMS refuses Sundays and anything past three days, as the real one is said to."""
    requests = ["today evening", "tomorrow evening", "day after tomorrow evening", "sunday evening", "friday evening"]
    for today in (MON, TUE, WED, THU, FRI, SAT, SUN):
        fake_clock.ist = at(today, 10)
        fake_clock.time += 60  # a new minute, so the 35 bookings stay under our own 25-a-minute limit
        for request_text in requests:
            awb = f"{today:%a}-{request_text}"
            chat, _ = conversation.start(fake_tms.add_ndr(awb), GOOD_KEY)
            say(chat, request_text)

            reply = say(chat, "yes")

            assert reply.startswith("Done."), (awb, reply)
            day = datetime.fromisoformat(booked(fake_tms, awb)["date"]).date()
            assert day.weekday() != 6
            assert today <= day <= today + timedelta(days=3)


# One part at a time


def test_a_day_alone_gets_asked_for_the_time_of_day(chat):
    assert "Which time of day" in say(chat, "tomorrow")
    assert "Thursday, 24 Dec in the evening" in say(chat, "evening")


def test_a_slot_alone_gets_asked_for_the_day(chat):
    assert "Which day" in say(chat, "in the evening")
    assert "Thursday, 24 Dec in the evening" in say(chat, "tomorrow")


def test_during_a_read_back_a_new_slot_or_day_changes_only_that_part(fake_tms, chat):
    say(chat, "tomorrow morning")

    assert "Thursday, 24 Dec in the evening" in say(chat, "evening please")
    assert "Friday, 25 Dec in the evening" in say(chat, "friday")

    say(chat, "yes")
    assert booked(fake_tms) == {"date": FRI.isoformat(), "slot": "evening"}


def test_a_no_wipes_the_proposal(chat):
    say(chat, "tomorrow morning")
    say(chat, "no")

    assert "Which day" in say(chat, "evening")  # tomorrow is not carried over from the rejected proposal


def test_two_days_in_one_message_are_asked_about_not_guessed(chat):
    assert "Please tell me a day" in say(chat, "tomorrow or friday evening")
    assert "Friday, 25 Dec in the evening" in say(chat, "friday evening")


# Messages that are not a request


def test_an_unclear_message_during_a_read_back_repeats_the_question(fake_tms, chat):
    say(chat, "tomorrow evening")

    reply = say(chat, "hmm let me think")
    assert reply == (
        "Please reply yes or no. To confirm: we will deliver on Thursday, 24 Dec in the evening. Is this correct?"
    )

    say(chat, "yes")
    assert booked(fake_tms) == {"date": THU.isoformat(), "slot": "evening"}


def test_a_day_word_in_a_longer_message_about_something_else_is_not_a_request(chat):
    reply = say(chat, "What is the weather like today?")

    assert "Please tell me a day" in reply
    assert conversation._load(chat).proposed_date is None


def test_a_refused_day_is_not_taken_as_a_request(chat):
    assert "Please tell me a day" in say(chat, "not tomorrow morning")
    assert conversation._load(chat).proposed_date is None


def test_a_yes_with_nothing_to_confirm_writes_nothing(fake_tms, chat):
    assert "Please tell me a day" in say(chat, "yes")
    assert fake_tms.write_keys == []


# Housekeeping


def test_a_message_for_an_unknown_conversation_gets_none():
    assert handle_message("no-such-conversation", "hello") is None
    assert conversation._locks == {}  # and it leaves nothing behind in memory


def test_ten_yeses_at_the_same_moment_are_handled_one_after_another(fake_tms, chat):
    say(chat, "tomorrow evening")

    answers = at_the_same_moment([lambda: say(chat, "yes") for _ in range(10)])

    assert sum(answer.startswith("Done.") for answer in answers) == 1  # one of them booked it
    assert sum("already booked" in answer for answer in answers) == 9  # the rest were told so
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1
    assert len(fake_tms.write_keys) == 1


# A new address


def test_an_address_is_read_back_and_written_only_on_the_yes(fake_tms, chat):
    assert say(chat, ADDRESS) == ADDRESS_READ_BACK
    assert written(fake_tms) == []

    reply = say(chat, "Yes, correct")

    assert reply.startswith("Done. Your address is updated")
    assert written(fake_tms) == ["ADDRESS_UPDATED"]  # and no re-attempt beside it
    assert fake_tms.shipments["AWB1"]["address"] == {
        "line1": "Flat 9, Hill View, Temple Road",  # exactly as typed
        "landmark": "Apollo Clinic",
        "pincode": "500032",
        "city": "Mumbai",  # the city is left as it was
    }
    assert chat_row(chat).state == "closed"


def test_a_pincode_of_the_wrong_length_is_refused_and_only_the_pincode_is_asked_for(fake_tms, chat):
    reply = say(chat, "Flat 9, Hill View, Temple Road, near Apollo Clinic, pincode 50003")
    assert reply == "50003 is not a valid pincode: a pincode has 6 digits. Please send only the 6-digit pincode."
    assert chat_row(chat).state == "awaiting_pincode"

    assert say(chat, "Sorry, the right one is 500032") == ADDRESS_READ_BACK  # the rest of the address was kept

    say(chat, "yes")
    assert fake_tms.shipments["AWB1"]["address"]["pincode"] == "500032"
    assert written(fake_tms) == ["ADDRESS_UPDATED"]
    assert not any("50003" == path.split("/")[-1] for _, path in fake_tms.calls)  # the wrong one never reached the TMS


def test_a_pincode_the_courier_does_not_deliver_to_is_asked_for_again_and_the_desk_is_told(fake_tms, chat):
    reply = say(chat, "Flat 9, Hill View, Temple Road, near Apollo Clinic, pincode 110001")

    assert reply.startswith("We do not deliver to pincode 110001.")
    assert chat_row(chat).state == "awaiting_pincode"
    assert chat_row(chat).flagged == "pincode not served"

    assert say(chat, "500032") == ADDRESS_READ_BACK


def test_a_pincode_check_that_gets_no_answer_is_not_called_a_wrong_pincode(fake_tms, chat):
    fake_tms.fail_next_reads = MAX_ATTEMPTS

    assert say(chat, ADDRESS) == english("pincode_not_checked")
    assert chat_row(chat).state == "awaiting_pincode"

    assert say(chat, "500032") == ADDRESS_READ_BACK


def test_a_pincode_the_courier_said_yes_to_is_not_looked_up_twice(fake_tms, chat):
    say(chat, "Flat 9, Hill View, Temple Road, 500032")
    say(chat, "near Apollo Clinic")

    assert fake_tms.calls.count(("GET", "/v1/pincodes/500032")) == 1


def test_an_address_with_no_landmark_says_so_and_can_still_be_confirmed(fake_tms, chat):
    reply = say(chat, "Flat 9, Hill View, Temple Road, 500032")
    assert reply == (
        "To confirm, the new address is: Flat 9, Hill View, Temple Road, pincode 500032. "
        'No landmark was given. You can add one by replying, for example, "near City Mall". Is this correct?'
    )

    say(chat, "yes")
    assert fake_tms.shipments["AWB1"]["address"]["line1"] == "Flat 9, Hill View, Temple Road"
    assert "landmark" not in fake_tms.shipments["AWB1"]["address"]


def test_a_landmark_sent_after_the_read_back_is_added_to_the_address(fake_tms, chat):
    say(chat, "Flat 9, Hill View, Temple Road, 500032")

    assert say(chat, "near Apollo Clinic") == ADDRESS_READ_BACK

    say(chat, "yes")
    assert fake_tms.shipments["AWB1"]["address"]["landmark"] == "Apollo Clinic"


def test_an_address_with_no_pincode_is_asked_for_it(chat):
    assert say(chat, "House 9, Hill View, Temple Road, near Apollo Clinic") == english("ask_pincode")
    assert "House 9, Hill View, Temple Road, landmark Apollo Clinic, pincode 500032" in say(chat, "500032")


def test_an_address_with_a_day_and_slot_is_read_back_once_and_written_in_order(fake_tms, chat):
    reply = say(chat, "Flat 9, Hill View, Temple Road, near Apollo Clinic, 500032. Please come tomorrow evening")
    assert reply == (
        "To confirm, the new address is: Flat 9, Hill View, Temple Road, landmark Apollo Clinic, pincode 500032. "
        "We will deliver there on Thursday, 24 Dec in the evening. Is this correct?"
    )
    assert written(fake_tms) == []

    reply = say(chat, "yes")

    assert reply == "Done. Your address is updated and your delivery is booked for Thursday, 24 Dec in the evening. Thank you."
    assert written(fake_tms) == ["ADDRESS_UPDATED", "REATTEMPT_SCHEDULED"]
    assert booked(fake_tms) == {"date": THU.isoformat(), "slot": "evening"}


def test_a_day_and_slot_sent_while_a_pincode_is_awaited_are_kept_for_the_read_back(chat):
    say(chat, "Flat 9, Hill View, Temple Road, near Apollo Clinic, pincode 50003")

    assert "6-digit pincode" in say(chat, "tomorrow evening")  # still needs the pincode first
    reply = say(chat, "500032")

    assert "pincode 500032." in reply
    assert "We will deliver there on Thursday, 24 Dec in the evening." in reply


def test_a_no_to_an_address_asks_for_the_address_again(fake_tms, chat):
    say(chat, ADDRESS)

    assert say(chat, "no") == english("ask_address_again")
    assert chat_row(chat).line1 is None
    assert "Please tell me a day" in say(chat, "yes")  # nothing is left to say yes to
    assert written(fake_tms) == []


def test_a_pincode_or_landmark_with_no_address_to_go_with_it_is_not_understood(chat):
    assert say(chat, "500032") == english("help")

    say(chat, "tomorrow evening")
    assert say(chat, "500032").startswith("Please reply yes or no.")


# Paying online


def test_paying_online_is_read_back_and_switched_only_on_the_yes(fake_tms, chat):
    reply = say(chat, "I want to pay online")
    assert reply == (
        "To confirm: we will switch this order to online payment and you will receive a payment link. Is this correct?"
    )
    assert written(fake_tms) == []

    reply = say(chat, "Yes, correct")

    assert reply.startswith("Done. This order is switched to online payment.")
    assert "http" not in reply  # the TMS sends the link, the chat never does
    assert written(fake_tms) == ["PAYMENT_LINK_SENT"]  # and no re-attempt beside it
    assert fake_tms.shipments["AWB1"]["payment_mode"] == "PREPAID_PENDING"


def test_a_no_to_paying_online_changes_nothing(fake_tms, chat):
    say(chat, "I want to pay online")

    assert say(chat, "no") == english("ask_what_to_change")
    assert written(fake_tms) == []


# Not ordered, or not wanted


@pytest.mark.parametrize(
    "text, reason",
    [
        ("I did not order this, please cancel it", "Customer says they did not order this"),
        ("I do not want this parcel any more", "Customer no longer wants the order"),
    ],
)
def test_a_refusal_is_read_back_without_persuasion_and_returned_only_on_the_yes(fake_tms, chat, text, reason):
    assert say(chat, text) == "To confirm: we will cancel the delivery and return the parcel. Is this correct?"
    assert written(fake_tms) == []

    reply = say(chat, "Yes, correct")

    assert reply == "Done. The delivery is cancelled and the parcel will be returned. Thank you."
    assert written(fake_tms) == ["RTO_CONFIRMED"]
    assert fake_tms.shipments["AWB1"]["status"] == "RTO_CONFIRMED"
    assert json.loads(fake_tms.shipments["AWB1"]["timeline"][-1]["detail"]) == {"reason": reason}


# Replies that never write


def test_a_discount_is_never_promised_and_nothing_is_written(fake_tms, chat):
    reply = say(chat, "Can I get a discount on this?")

    assert reply == english("no_price_change")
    assert "new delivery" in reply and "return" in reply  # the two things that can be done
    assert "discount" not in reply.lower() and "refund" not in reply.lower()
    assert "Please tell me a day" in say(chat, "yes")  # a yes to that books nothing
    assert fake_tms.write_keys == []


def test_a_demand_in_the_middle_of_a_read_back_drops_what_was_pending(fake_tms, chat):
    say(chat, "tomorrow evening")
    say(chat, "Give me a discount first")

    say(chat, "yes")

    assert fake_tms.write_keys == []


def test_rudeness_gets_one_polite_reply_a_way_to_reach_a_person_and_no_write(fake_tms, chat):
    reply = say(chat, "You are all useless")

    assert config.DESK_CONTACT in reply
    assert chat_row(chat).flagged == "abuse"
    assert fake_tms.write_keys == []
    flags = [event for event in events.timeline(tenant_of(GOOD_KEY), "NDR-AWB1") if event["kind"] == "flagged"]
    assert [flag["detail"] for flag in flags] == [{"reason": "abuse"}]


def test_rudeness_with_the_word_stop_in_it_does_not_opt_the_customer_out(fake_tms, chat):
    say(chat, "Useless service, stop bothering me")

    assert chat_row(chat).state == "open"
    assert fake_tms.write_keys == []


def test_rudeness_in_the_middle_of_a_read_back_drops_what_was_pending(fake_tms, chat):
    say(chat, "tomorrow evening")
    say(chat, "You are all useless")

    say(chat, "yes")

    assert fake_tms.write_keys == []


def test_the_second_message_that_cannot_be_understood_flags_the_chat_and_the_assistant_keeps_listening(
    fake_tms, fake_model, chat
):
    assert say(chat, "Who won the election?") == english("help")
    assert chat_row(chat).flagged is None

    assert say(chat, "hello there") == english("help")
    assert chat_row(chat).flagged == "could not understand the customer"

    assert "Thursday, 24 Dec in the evening" in say(chat, "tomorrow evening")
    assert fake_tms.write_keys == []


def test_an_off_topic_message_is_steered_back_and_does_not_count_towards_the_flag(fake_model, chat):
    fake_model.default = answer("off_topic")

    assert say(chat, "Who won the match?") == english("help")
    assert say(chat, "And who is playing next?") == english("help")
    assert chat_row(chat).flagged is None


# STOP


def test_stop_is_written_at_once_confirmed_once_and_followed_by_silence(fake_tms, chat):
    assert handle_message(chat, "STOP") == ["You will not receive any more messages about this order."]
    assert fake_tms.shipments["AWB1"]["opted_out"] is True
    assert written(fake_tms) == ["CUSTOMER_OPTED_OUT"]

    for later in ["hello", "tomorrow evening", "yes", "STOP"]:
        assert handle_message(chat, later) == []
    assert written(fake_tms) == ["CUSTOMER_OPTED_OUT"]


def test_stop_in_the_middle_of_a_read_back_books_nothing(fake_tms, chat):
    say(chat, "tomorrow evening")

    say(chat, "STOP")

    assert written(fake_tms) == ["CUSTOMER_OPTED_OUT"]
    assert handle_message(chat, "yes") == []


def test_an_opt_out_whose_answer_was_lost_is_finished_later_and_written_once(fake_tms, chat):
    fake_tms.lose_next_write_responses = MAX_ATTEMPTS

    assert say(chat, "STOP") == english("opted_out")
    assert chat_row(chat).state == "opted_out"

    background.run_once()
    assert written(fake_tms) == ["CUSTOMER_OPTED_OUT"]


def test_no_new_chat_is_opened_for_a_customer_who_opted_out(fake_tms, chat):
    say(chat, "STOP")

    same_chat, messages = conversation.start(fake_tms.ndrs["AWB1"], GOOD_KEY)

    assert (same_chat, messages) == (chat, [])


def test_stop_after_the_chat_has_closed_is_still_obeyed(fake_tms, chat):
    other, _ = conversation.start(fake_tms.add_ndr("AWB2"), GOOD_KEY)  # an open chat keeps the account's key stored
    say(chat, "tomorrow evening")
    say(chat, "yes")

    assert say(chat, "STOP") == english("opted_out")

    assert written(fake_tms) == ["REATTEMPT_SCHEDULED", "CUSTOMER_OPTED_OUT"]
    assert handle_message(chat, "hello") == []


def test_stop_when_the_key_is_no_longer_stored_still_silences_the_chat_and_tells_the_desk(fake_tms, chat):
    say(chat, "tomorrow evening")
    say(chat, "yes")  # the chat closes, and with no other chat open its key is deleted

    assert say(chat, "STOP") == english("opted_out")

    assert chat_row(chat).state == "opted_out"
    assert chat_row(chat).flagged == "opt-out not sent to the TMS"
    assert handle_message(chat, "hello") == []


# After the chat has closed


@pytest.mark.parametrize(
    "request_text, status",
    [
        (ADDRESS, "Your address is already updated for the next delivery attempt."),
        ("I want to pay online", "This order is already switched to online payment. The payment link will reach you separately."),
        ("Please cancel this order", "The delivery is already cancelled and the parcel is being returned."),
    ],
)
def test_a_message_after_the_chat_has_closed_gets_what_was_done_and_writes_nothing(fake_tms, chat, request_text, status):
    say(chat, request_text)
    say(chat, "yes")
    writes = len(fake_tms.write_keys)

    for later in ["hello", "yes", "tomorrow evening", "I want to pay online", "You are all useless"]:
        assert say(chat, later) == status
    assert len(fake_tms.write_keys) == writes


# When the TMS says no


def test_a_booking_the_tms_refuses_is_not_called_booked_and_the_desk_is_told(fake_tms, chat):
    say(chat, "tomorrow evening")
    fake_tms.shipments["AWB1"]["opted_out"] = True  # the TMS now refuses every write for this shipment

    assert say(chat, "yes") == english("could_not_book")

    assert chat_row(chat).state == "open"
    assert chat_row(chat).flagged == "the TMS refused: reattempt"
    assert booked(fake_tms) is None


def test_an_address_the_tms_refuses_is_left_with_the_desk(fake_tms, chat):
    say(chat, ADDRESS)
    fake_tms.shipments["AWB1"]["opted_out"] = True

    assert say(chat, "yes") == english("could_not_do")

    assert chat_row(chat).state == "open"
    assert chat_row(chat).flagged == "the TMS refused: address"
    assert chat_row(chat).line1 is None


def test_when_the_address_is_written_and_the_booking_refused_a_new_day_finishes_the_job_without_a_second_address_write(
    fake_tms, chat
):
    # The chat's clock says Saturday while the pretend TMS is still on Wednesday,
    # so the Monday this chat offers is a date the TMS refuses.
    saturday = at(SAT, 10)
    say(chat, "Flat 9, Hill View, Temple Road, near Apollo Clinic, 500032. Please come tomorrow evening", now=saturday)

    assert say(chat, "yes", now=saturday) == english("could_not_book")
    assert written(fake_tms) == ["ADDRESS_UPDATED"]

    say(chat, "tomorrow evening")
    assert say(chat, "yes").startswith("Done.")
    assert written(fake_tms) == ["ADDRESS_UPDATED", "REATTEMPT_SCHEDULED"]


# Changing one's mind before the yes


def test_a_new_request_replaces_an_offer_of_another_kind(fake_tms, chat):
    say(chat, "I want to pay online")
    assert "Thursday, 24 Dec in the evening" in say(chat, "tomorrow evening")

    say(chat, "yes")

    assert written(fake_tms) == ["REATTEMPT_SCHEDULED"]


def test_half_a_new_request_already_takes_the_place_of_an_offer_of_another_kind(fake_tms, chat):
    say(chat, "I want to pay online")

    assert say(chat, "evening") == english("ask_day")

    assert chat_row(chat).proposal is None  # the offer to pay online is no longer waiting for a yes
    assert "Please tell me a day" in say(chat, "yes")
    assert fake_tms.write_keys == []


def test_an_address_sent_after_a_day_and_slot_is_added_to_them(fake_tms, chat):
    say(chat, "tomorrow evening")

    reply = say(chat, ADDRESS)

    assert "pincode 500032. We will deliver there on Thursday, 24 Dec in the evening." in reply
    say(chat, "yes")
    assert written(fake_tms) == ["ADDRESS_UPDATED", "REATTEMPT_SCHEDULED"]
