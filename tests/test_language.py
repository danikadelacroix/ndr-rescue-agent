"""Which language a customer is writing in, and which language a chat opens in."""

import pytest

from app.language import LANGUAGES, for_ndr, of_text


def test_the_four_languages():
    assert LANGUAGES == ("en", "hinglish", "hi", "ta")


# The language of one message


@pytest.mark.parametrize(
    "text",
    ["Please bring it tomorrow evening", "I was not at home", "This is not my order", "Can you come on Friday?"],
)
def test_english(text):
    assert of_text(text) == "en"


@pytest.mark.parametrize(
    "text",
    ["Kal shaam ko aa jao", "Mujhe yeh order nahi chahiye", "Ghar pe koi nahi tha", "Aaj nahi, parso subah theek hai"],
)
def test_hindi_in_roman_letters_is_hinglish(text):
    assert of_text(text) == "hinglish"


def test_hinglish_with_english_words_mixed_in_is_still_hinglish():
    assert of_text("Please kal evening deliver kar do") == "hinglish"


@pytest.mark.parametrize("text", ["कल शाम को भेज दीजिए", "मुझे यह नहीं चाहिए", "हाँ"])
def test_hindi_script_is_hindi(text):
    assert of_text(text) == "hi"


@pytest.mark.parametrize("text", ["நாளை மாலை வாருங்கள்", "எனக்கு இது வேண்டாம்", "ஆம்"])
def test_tamil_script_is_tamil(text):
    assert of_text(text) == "ta"


def test_an_address_in_roman_letters_inside_a_hindi_or_tamil_sentence_does_not_change_the_language():
    assert of_text("पता गलत है। Flat 5, Sunrise Towers, Petrol Pump के पास, पिनकोड 226010") == "hi"
    assert of_text("முகவரி தவறு. 27, Kamaraj Salai, Bus Stand அருகில், பின்கோடு 600020") == "ta"


@pytest.mark.parametrize(
    "text",
    ["STOP", "500032", "ok", "Yes", "No", "Flat 9, Hill View, Temple Road, 500032", "", "👍"],
)
def test_a_message_that_gives_no_sign_of_its_language(text):
    assert of_text(text) is None


def test_a_place_name_that_is_also_an_english_word_is_not_a_sign_of_english():
    assert of_text("12 Main Road, 560038") is None


# The language a chat opens in


def ndr(language=None, city="Mumbai"):
    return {"customer": {"name": "Asha", "preferred_language": language}, "address": {"city": city}}


@pytest.mark.parametrize("given, language", [("en", "en"), ("hi", "hi"), ("ta", "ta"), ("hinglish", "hinglish")])
def test_a_chat_opens_in_the_language_on_the_order(given, language):
    assert for_ndr(ndr(given, city="Pune")) == language


def test_the_language_on_the_order_is_read_in_any_case_and_with_spaces():
    assert for_ndr(ndr(" Hinglish ")) == "hinglish"
    assert for_ndr(ndr("TA")) == "ta"


def test_a_language_written_out_as_a_word_is_understood():
    assert for_ndr(ndr("Hindi", city="Pune")) == "hi"
    assert for_ndr(ndr("tamil", city="Pune")) == "ta"


@pytest.mark.parametrize("city, language", [("Chennai", "ta"), ("coimbatore", "ta"), ("Lucknow", "hi"), ("Pune", "en")])
def test_with_no_language_on_the_order_the_citys_usual_language_is_used(city, language):
    assert for_ndr(ndr(None, city)) == language


def test_a_language_we_do_not_write_falls_back_to_the_city_and_then_to_english():
    assert for_ndr(ndr("bn", "Chennai")) == "ta"
    assert for_ndr(ndr("bn", "Kolkata")) == "en"


def test_an_order_with_missing_parts_still_opens_in_english():
    assert for_ndr({}) == "en"
    assert for_ndr({"customer": None, "address": None}) == "en"


@pytest.mark.parametrize(
    "order",
    [
        {"customer": "Asha", "address": "12 Lake Road"},
        {"customer": ["Asha"], "address": ["Mumbai"]},
        {"customer": {"preferred_language": 7}, "address": {"city": 400021}},
        {"customer": {"preferred_language": {"code": "hi"}}, "address": {"city": ["Lucknow"]}},
    ],
)
def test_an_order_whose_parts_are_the_wrong_kind_of_thing_still_opens_in_english(order):
    assert for_ndr(order) == "en"


def test_a_customer_record_of_the_wrong_kind_does_not_hide_the_city():
    assert for_ndr({"customer": "Asha", "address": {"city": "Chennai"}}) == "ta"
