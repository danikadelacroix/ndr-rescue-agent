import pytest

from app.extract import (
    Address,
    clauses,
    find_address,
    find_day_and_slot,
    find_pincode,
    is_no,
    is_valid_pincode,
    is_yes,
    looks_like_address,
    normalise,
)

# Plain words


def test_normalise_drops_case_and_punctuation():
    assert normalise("Yes, correct!") == "yes correct"
    assert normalise("  Don't   come ") == "dont come"


def test_hindi_and_tamil_words_stay_in_one_piece():
    # Python's own word pattern (\w) cuts these words at every vowel sign.
    assert normalise("परसों सुबह को भेज दीजिए।") == "परसों सुबह को भेज दीजिए"
    assert normalise("நாளை மறுநாள் மாலை வாருங்கள்.") == "நாளை மறுநாள் மாலை வாருங்கள்"


def test_a_message_is_cut_into_clauses_at_its_punctuation():
    assert clauses("I was out, come tomorrow. Thanks!") == [["i", "was", "out"], ["come", "tomorrow"], ["thanks"]]
    assert clauses("फ़ोन बंद था। कल शाम को भेज दीजिए।") == [["फ़ोन", "बंद", "था"], ["कल", "शाम", "को", "भेज", "दीजिए"]]


# Days and slots


@pytest.mark.parametrize(
    "message, day, slot",
    [
        ("Please come tomorrow evening", "tomorrow", "evening"),
        ("I was out of town. Deliver day after tomorrow in the morning please", "day_after", "morning"),
        ("today afternoon is fine", "today", "afternoon"),
        ("Phone silent pe tha. kal shaam ko bhej do", "tomorrow", "evening"),
        ("Haan chahiye, parso subah aa jao", "day_after", "morning"),
        ("aaj dopahar mein aa jao", "today", "afternoon"),
        ("कल शाम को भेज दीजिए।", "tomorrow", "evening"),
        ("जी, पार्सल परसों दोपहर तक पहुँचा दीजिए।", "day_after", "afternoon"),
        ("நாளை காலை வாருங்கள்.", "tomorrow", "morning"),
        ("நாளை மறுநாள் மாலை அனுப்புங்கள்.", "day_after", "evening"),
    ],
)
def test_a_day_and_a_slot_are_read_in_four_languages(message, day, slot):
    assert find_day_and_slot(message) == (day, slot)


def test_the_longest_phrase_wins():
    assert find_day_and_slot("day after tomorrow morning works") == ("day_after", "morning")
    assert find_day_and_slot("நாளை மறுநாள் மதியம்") == ("day_after", "afternoon")  # "நாளை" alone is tomorrow


@pytest.mark.parametrize(
    "message, day",
    [
        ("Friday evening please", "friday"),
        ("shanivar shaam ko aana", "saturday"),
        ("सोमवार शाम को भेज दीजिए", "monday"),
        ("வெள்ளிக்கிழமை மாலை வாருங்கள்", "friday"),
    ],
)
def test_weekday_names_are_read(message, day):
    assert find_day_and_slot(message) == (day, "evening")


def test_only_a_day_or_only_a_slot_gives_just_that_part():
    assert find_day_and_slot("tomorrow") == ("tomorrow", None)
    assert find_day_and_slot("in the evening") == (None, "evening")
    assert find_day_and_slot("hello?") == (None, None)


def test_two_days_or_two_slots_are_not_guessed_between():
    assert find_day_and_slot("tomorrow or friday evening") == (None, "evening")
    assert find_day_and_slot("tomorrow morning or evening") == ("tomorrow", None)
    assert find_day_and_slot("today morning or tomorrow evening") == (None, None)


def test_the_same_day_said_twice_is_still_one_day():
    assert find_day_and_slot("tomorrow, yes tomorrow evening") == ("tomorrow", "evening")


def test_a_clause_with_a_not_in_it_is_skipped():
    assert find_day_and_slot("not tomorrow morning") == (None, None)
    assert find_day_and_slot("kal mat aana") == (None, None)
    assert find_day_and_slot("Don't come in the evening") == (None, None)
    # The "not" is about something else, in another clause, so the request stands.
    assert find_day_and_slot("Main ghar pe nahi tha, kal shaam ko aa jao") == ("tomorrow", "evening")
    assert find_day_and_slot("I was not home today, come tomorrow evening") == ("tomorrow", "evening")
    assert find_day_and_slot("Tomorrow, but not in the evening") == ("tomorrow", None)


def test_a_day_word_inside_a_longer_word_is_not_a_day():
    assert find_day_and_slot("Kalyan Nagar wala address hai") == (None, None)  # "kal" is tomorrow, "Kalyan" is a place
    assert find_day_and_slot("the evenings are busy") == (None, None)


# Yes and no


@pytest.mark.parametrize("message", ["Yes, correct", "yes", "OK", "Haan sahi hai", "हाँ, सही है", "हां", "ஆம், சரி"])
def test_a_yes_in_four_languages(message):
    assert is_yes(message)
    assert not is_no(message)


@pytest.mark.parametrize("message", ["No", "no, wrong", "Nahi, galat hai", "नहीं", "இல்லை, தவறு"])
def test_a_no_in_four_languages(message):
    assert is_no(message)
    assert not is_yes(message)


def test_a_yes_counts_only_when_it_is_the_whole_message():
    assert not is_yes("yes but make it evening")
    assert not is_yes("yes please bring it. Friday morning is fine")
    assert not is_no("no problem")


# Pincodes


def test_the_pincode_is_the_last_pincode_like_number_exactly_as_typed():
    assert find_pincode("Flat 302, Sector 21, pincode 560001") == "560001"
    assert find_pincode("Sorry, it is 400001") == "400001"
    assert find_pincode("12 Lake Road, 56000") == "56000"  # a digit short: returned as typed, not repaired
    assert find_pincode("12 Lake Road, 5600011") == "5600011"  # a digit too many: the same
    assert find_pincode("Flat 302, Sector 21") is None


def test_a_long_flat_number_before_the_pincode_is_not_the_pincode():
    assert find_pincode("Flat 1204, Tower 3, Lake Road, 560001") == "560001"
    assert find_address("Flat 1204, Lake Road, near City Mall, 560001") == Address("Flat 1204, Lake Road", "City Mall", "560001")


def test_a_phone_number_is_not_taken_for_a_pincode():
    assert find_pincode("My number is 9000000000") is None
    assert find_pincode("12 Lake Road, 560001. Call me on 9000000000") == "560001"


def test_only_six_digits_make_a_valid_pincode():
    assert is_valid_pincode("560001")
    assert not is_valid_pincode("56000")
    assert not is_valid_pincode("5600011")
    assert not is_valid_pincode("56000a")
    assert not is_valid_pincode("५६०००१")  # the TMS takes plain digits only


# Addresses


@pytest.mark.parametrize(
    "message, line1, landmark, pincode",
    [
        (
            "The address is wrong. It is Flat 12, Rose Villa, MG Road, near City Mall, pincode 560001",
            "Flat 12, Rose Villa, MG Road",
            "City Mall",
            "560001",
        ),
        (
            "House number was left out. Full address: C-4, Lake View Colony, landmark Post Office, 411001",
            "C-4, Lake View Colony",
            "Post Office",
            "411001",
        ),
        (
            "Address galat hai. Plot 7, Gandhi Nagar, Hanuman Mandir ke paas, pincode 302001",
            "Plot 7, Gandhi Nagar",
            "Hanuman Mandir",
            "302001",
        ),
        (
            "Ghar ka number nahi likha tha. 22, Nehru Street, landmark Bus Stand, pin 600001",
            "22, Nehru Street",
            "Bus Stand",
            "600001",
        ),
        (
            "पता गलत है। Flat 5, Sunrise Towers, Petrol Pump के पास, पिनकोड 226001",
            "Flat 5, Sunrise Towers",
            "Petrol Pump",
            "226001",
        ),
        (
            "முகவரி தவறு. 27, Kamaraj Salai, 2nd Cross, Bus Stand அருகில், பின்கோடு 600002",
            "27, Kamaraj Salai, 2nd Cross",
            "Bus Stand",
            "600002",
        ),
    ],
)
def test_an_address_is_split_into_line_1_landmark_and_pincode(message, line1, landmark, pincode):
    assert find_address(message) == Address(line1, landmark, pincode)


def test_a_wrong_length_pincode_is_kept_as_typed_with_the_rest_of_the_address():
    address = find_address("The address is wrong. It is Flat 12, Rose Villa, near City Mall, pincode 56000")

    assert address == Address("Flat 12, Rose Villa", "City Mall", "56000")
    assert not is_valid_pincode(address.pincode)


def test_an_address_without_a_landmark_has_none():
    assert find_address("Flat 12, Rose Villa, MG Road, 560001") == Address("Flat 12, Rose Villa, MG Road", None, "560001")


def test_parts_after_the_landmark_stay_in_line_1():
    address = find_address("Flat 2, Rose Villa, near City Mall, Andheri West, Mumbai - 400058")

    assert address == Address("Flat 2, Rose Villa, Andheri West, Mumbai", "City Mall", "400058")


def test_an_address_with_no_house_number_is_still_read():
    address = find_address("Address galat hai. Rose Villa, MG Road, landmark: City Mall, pincode: 560001")

    assert address == Address("Rose Villa, MG Road", "City Mall", "560001")


def test_a_place_name_that_ends_in_pin_is_not_cut():
    assert find_address("Flat 3, Turpin 560001").line1 == "Flat 3, Turpin"


def test_a_phone_number_after_the_address_is_left_out():
    address = find_address("Flat 12, Rose Villa, near City Mall, 560001. Call me on 9000000000")

    assert address == Address("Flat 12, Rose Villa", "City Mall", "560001")


def test_a_comma_in_the_opening_sentence_does_not_put_it_in_the_address():
    address = find_address("Sorry, the address was wrong. It is Flat 12, Rose Villa, near City Mall, 560001")

    assert address.line1 == "Flat 12, Rose Villa"


def test_a_message_that_is_not_an_address_gives_none():
    assert find_address("Please come tomorrow evening") is None
    assert find_address("Sorry, 400001 hai") is None  # a pincode on its own is not an address
    assert find_address("मेरा नंबर 9000000000 है") is None


# Does a message read like an address? One that does is never shown to a model.


@pytest.mark.parametrize(
    "text",
    [
        "Flat 12, Rose Villa, near City Mall, 560001",  # one find_address can read
        "House 22 Gandhi Nagar second floor",  # a numbered word and a number
        "Flat 4B, Sunrise Apartments, MG Road",  # two address words
        "door no 5 behind the temple",
        "12 Lake Road",  # a number, then a street
        "3rd floor, the blue building",
        "plot number 44",
        "मकान 12, गली 3, शांति नगर",
        "எண் 7, காந்தி தெரு, அண்ணா நகர்",
        "I live in Shanti Colony, Station Road",
    ],
)
def test_a_message_that_reads_like_an_address(text):
    assert looks_like_address(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "Come tomorrow evening",
        "I want a discount",
        "Why is it late? The road was blocked they said",  # one address word, no number
        "I paid 1500 already",
        "Call me on 98765 43210",
        "I called 3 times",
        "Come after 5 pm",
        "Deliver it to my office instead",
        "It is on MG Road",  # a street named on its own is not an address
        "kal 5 baje aana",
    ],
)
def test_a_message_that_does_not_read_like_an_address(text):
    assert looks_like_address(text) is False


@pytest.mark.parametrize("text", ["Call me on 98765 43210", "My number is +91 98765-43210", "Ring (022) 2765 4321 after 5"])
def test_a_phone_number_typed_with_spaces_is_not_read_as_a_pincode(text):
    assert find_pincode(text) is None


def test_a_pincode_beside_a_spaced_phone_number_is_still_found():
    assert find_pincode("Pincode 500032, call 98765 43210") == "500032"
