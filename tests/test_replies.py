"""The words the assistant says, in four languages.

These tests cannot say whether a sentence is good Hindi or good Tamil. They
check what code can check: nothing is missing, each language is in its own
script, and every word we ask the customer to type is a word we can read.
"""

import string
from datetime import date

import pytest

from app import extract, replies
from app.language import LANGUAGES, of_text
from app.understand import understand

SITUATIONS = sorted(replies.TEXT)
OPENERS = sorted(replies.OPENERS)
EVERY_TEXT = [(name, language) for name in SITUATIONS for language in LANGUAGES]
THURSDAY = date(2026, 12, 24)


def blanks_in(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def in_hindi_script(text: str) -> bool:
    return any("\u0900" <= char <= "\u097f" for char in text)


def in_tamil_script(text: str) -> bool:
    return any("\u0b80" <= char <= "\u0bff" for char in text)


def words_of(text: str) -> list[str]:
    return extract.normalise(text).split()


# Nothing is missing


@pytest.mark.parametrize("table", [replies.TEXT, replies.OPENERS])
def test_every_situation_is_written_in_all_four_languages(table):
    for name, versions in table.items():
        assert sorted(versions) == sorted(LANGUAGES), name
        assert all(text.strip() for text in versions.values()), name


@pytest.mark.parametrize("table", [replies.TEXT, replies.OPENERS])
def test_each_language_has_the_same_blanks_to_fill_as_the_english(table):
    for name, versions in table.items():
        for language in LANGUAGES:
            assert blanks_in(versions[language]) == blanks_in(versions["en"]), (name, language)


def test_the_small_word_tables_cover_all_four_languages():
    for table in (replies.SLOTS, replies.WEEKDAYS, replies.MONTHS, replies.GREETING, replies.STOP_LINE):
        assert sorted(table) == sorted(LANGUAGES)
    for language in LANGUAGES:
        assert sorted(replies.SLOTS[language]) == ["afternoon", "evening", "morning"]
        assert len(replies.WEEKDAYS[language]) == 7
        assert len(replies.MONTHS[language]) == 12


def test_a_language_we_do_not_write_is_answered_in_english():
    assert replies.say("bn", "is_this_correct") == replies.say("en", "is_this_correct")


def test_a_situation_that_does_not_exist_is_an_error_not_an_empty_reply():
    with pytest.raises(KeyError):
        replies.say("en", "no_such_situation")


# Each language is in its own script


@pytest.mark.parametrize("name, language", EVERY_TEXT)
def test_each_reply_is_in_its_own_script(name, language):
    text = replies.TEXT[name][language]

    assert in_hindi_script(text) == (language == "hi"), text
    assert in_tamil_script(text) == (language == "ta"), text


@pytest.mark.parametrize("name, language", [(name, language) for name in OPENERS for language in LANGUAGES])
def test_each_opener_is_in_its_own_script(name, language):
    text = replies.opener(language, name, name="Asha", brand="Wakefit", item="Kurta")

    assert in_hindi_script(text) == (language == "hi"), text
    assert in_tamil_script(text) == (language == "ta"), text


@pytest.mark.parametrize("name, language", EVERY_TEXT)
def test_a_reply_of_any_length_reads_as_its_own_language(name, language):
    text = replies.TEXT[name][language].format_map(dict.fromkeys(blanks_in(replies.TEXT[name][language]), ""))

    if len(words_of(text)) >= 4:
        assert of_text(text) == language, text


# What a reply may and may not hold


@pytest.mark.parametrize("name, language", EVERY_TEXT)
def test_no_reply_holds_a_link(name, language):
    text = replies.TEXT[name][language].lower()

    assert "http" not in text and "www." not in text


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_read_back_ends_in_one_question_and_a_closing_line_asks_nothing(language):
    assert replies.say(language, "is_this_correct").endswith("?")
    for name in SITUATIONS:
        text = replies.TEXT[name][language]
        if name.startswith("read_back_"):
            assert "?" not in text, name  # the one question is added after it
        if name.startswith(("done_", "status_")) or name == "opted_out":
            assert "?" not in text, name


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_reply_to_a_demand_promises_nothing_and_offers_a_delivery_or_a_return(language):
    text = replies.say(language, "no_price_change")

    assert understand(text).intent != "demand"  # none of the words a customer uses to ask for money off
    assert text.endswith("?")


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_polite_close_gives_the_desk_contact_and_the_way_to_stop(language):
    text = replies.say(language, "polite_close", contact="help@example.test")

    assert "help@example.test" in text
    assert "STOP" in text


# Every word we ask the customer to type is a word we can read


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("slot", ["morning", "afternoon", "evening"])
def test_a_slot_as_we_say_it_is_a_slot_we_can_read(language, slot):
    assert extract.find_day_and_slot(replies.SLOTS[language][slot])[1] == slot


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("name", ["ask_slot", "ask_day_and_slot", "help"])
def test_every_slot_is_offered_in_words_we_can_read(language, name):
    offered = words_of(replies.say(language, name))

    for slot, phrases in extract.SLOT_PHRASES.items():
        assert any(words_of(phrase)[0] in offered for phrase in phrases), (slot, offered)


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("name", ["ask_day", "ask_day_and_slot"])
def test_today_tomorrow_and_the_day_after_are_offered_in_words_we_can_read(language, name):
    offered = " ".join(words_of(replies.say(language, name)))

    for day in ("today", "tomorrow", "day_after"):
        assert any(" ".join(words_of(phrase)) in offered for phrase in extract.DAY_PHRASES[day]), (day, offered)


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_yes_and_no_we_ask_for_are_ones_we_can_read(language):
    asked = words_of(replies.say(language, "yes_or_no"))

    assert any(extract.is_yes(word) for word in asked), asked
    assert any(extract.is_no(word) for word in asked), asked


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_landmark_example_is_one_we_can_read(language):
    example = replies.say(language, "landmark_hint").split('"')[1]  # the part in quotes

    assert extract.find_landmark(example) == "City Mall"


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_commands_an_opener_offers_are_ones_we_understand(language):
    refused = replies.opener(language, "CUSTOMER_REFUSED", name="Asha", brand="Wakefit", item="Kurta")
    no_cash = replies.opener(language, "COD_NOT_READY", name="Asha", brand="Wakefit", item="Kurta")

    assert "CANCEL" in refused and understand("CANCEL").intent == "refuse"
    assert "PAY ONLINE" in no_cash and understand("PAY ONLINE").intent == "prepaid"
    assert understand("STOP").intent == "opt_out"


# Openers


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("reason", OPENERS)
def test_every_opener_names_the_customer_brand_and_item_and_ends_with_the_way_to_stop(language, reason):
    text = replies.opener(language, reason, name="Asha", brand="Wakefit", item="Kurta")

    assert "Asha" in text and "Wakefit" in text and "Kurta" in text
    assert text.endswith(replies.STOP_LINE[language])
    assert "STOP" in text
    assert "http" not in text


WHAT_AN_ORDER_MAY_LACK = [
    {},
    {"name": "Asha"},
    {"brand": "Wakefit"},
    {"item": "Kurta"},
    {"name": "Asha", "item": "Kurta"},
    {"brand": "Wakefit", "item": "Kurta"},
    {"name": "Asha", "brand": "Wakefit"},
]


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("reason", OPENERS)
@pytest.mark.parametrize("known", WHAT_AN_ORDER_MAY_LACK)
def test_an_opener_for_an_order_with_parts_missing_has_no_gap_in_it(language, reason, known):
    text = replies.opener(language, reason, **known)

    for leftover in ("None", "{", "}", "()", "( )", "  ", " ,", " ."):
        assert leftover not in text
    assert "Dellivery" in text
    assert text.endswith(replies.STOP_LINE[language])


@pytest.mark.parametrize("language", LANGUAGES)
def test_an_opener_greets_by_name_only_when_it_has_both_the_name_and_the_brand(language):
    assert "Asha" in replies.opener(language, None, name="Asha", brand="Wakefit")
    assert "Asha" not in replies.opener(language, None, name="Asha")
    assert "Wakefit" not in replies.opener(language, None, brand="Wakefit")


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("reason", OPENERS)
def test_an_opener_names_the_item_whenever_it_is_known(language, reason):
    assert "(Kurta)" in replies.opener(language, reason, item="Kurta")
    assert "(" not in replies.opener(language, reason)


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_plain_greeting_is_in_the_script_of_its_language(language):
    assert of_text(replies.GREETING_PLAIN[language]) == language


@pytest.mark.parametrize("language", LANGUAGES)
def test_an_opener_with_no_name_starts_with_the_plain_greeting_of_its_own_language(language):
    assert replies.opener(language, "CUSTOMER_NOT_REACHABLE", item="Kurta").startswith(replies.GREETING_PLAIN[language] + " ")


def test_the_plain_greeting_is_written_once_for_each_language():
    assert set(replies.GREETING_PLAIN) == set(LANGUAGES)
    assert len(set(replies.GREETING_PLAIN.values())) == len(LANGUAGES)


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("reason", list(replies.OPENERS))
def test_the_middle_of_an_opener_is_the_text_for_its_own_language_and_reason(language, reason):
    middle = replies.OPENERS[reason][language].format(item="Kurta")

    assert f" {middle} " in replies.opener(language, reason, name="Asha", brand="Wakefit", item="Kurta")


def test_each_reason_for_a_failed_delivery_has_its_own_opener():
    reasons = {"CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "FUTURE_DELIVERY_REQUESTED", "CUSTOMER_REFUSED", "COD_NOT_READY"}

    assert reasons < set(replies.OPENERS)
    english = [replies.OPENERS[reason]["en"] for reason in replies.OPENERS]
    assert len(set(english)) == len(english)


@pytest.mark.parametrize("reason", ["SOMETHING_NEW", None, ""])
def test_a_reason_we_do_not_know_gets_the_general_opener(reason):
    general = replies.opener("en", replies.ANY_REASON, name="Asha", brand="Wakefit", item="Kurta")

    assert replies.opener("en", reason, name="Asha", brand="Wakefit", item="Kurta") == general


def test_only_the_address_opener_asks_for_an_address():
    for reason in OPENERS:
        asks_for_address = "pincode" in replies.OPENERS[reason]["en"]
        assert asks_for_address == (reason == "ADDRESS_ISSUE"), reason


# Dates and slots in words


@pytest.mark.parametrize(
    "language, words",
    [
        ("en", "Thursday, 24 Dec"),
        ("hinglish", "Thursday, 24 Dec"),
        ("hi", "गुरुवार, 24 दिसंबर"),
        ("ta", "வியாழக்கிழமை, 24 டிசம்பர்"),
    ],
)
def test_a_date_in_words(language, words):
    assert replies.day_in_words(language, THURSDAY) == words


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_weekday_as_we_say_it_is_one_we_can_read(language):
    names = list(extract.DAY_PHRASES)[3:]  # monday to sunday, in order
    for number, said in enumerate(replies.WEEKDAYS[language]):
        assert extract.find_day_and_slot(said)[0] == names[number], said
