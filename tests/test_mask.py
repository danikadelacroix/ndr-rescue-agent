"""What is hidden in a message before a model or a log file sees it."""

import io
import logging

import pytest

from app.mask import LogFilter, mask

# Phone numbers the way people type them.
PHONES = [
    "9876543210",
    "98765 43210",
    "98765-43210",
    "987 654 3210",
    "+91 98765 43210",
    "+91-9876543210",
    "(022) 2765 4321",
    "2765 4321",  # a landline with no area code
    "9 8 7 6 5 4 3 2 1 0",
    "९८७६५४३२१०",  # Hindi digits
]
EMAILS = ["asha.rao@example.com", "ASHA_RAO+home@mail.example.co.in", "a@b.in"]


@pytest.mark.parametrize("phone", PHONES)
def test_a_phone_number_is_hidden_however_it_is_typed(phone):
    masked = mask(f"Call me on {phone} before you come")

    assert masked == "Call me on [phone] before you come"


@pytest.mark.parametrize("email", EMAILS)
def test_an_email_address_is_hidden(email):
    assert mask(f"Mail me at {email} please") == "Mail me at [email] please"


@pytest.mark.parametrize("number", ["4000", "400021", "1234567"])
def test_a_run_of_four_or_more_digits_is_hidden(number):
    assert mask(f"My order {number} is late") == "My order [number] is late"


@pytest.mark.parametrize("text", ["Come after 5 pm", "Flat 12 is mine", "Come on the 24th", "I called 3 times, 100 percent sure"])
def test_short_numbers_stay_so_a_time_of_day_can_still_be_read(text):
    assert mask(text) == text


def test_the_customers_name_is_hidden_whole_or_in_part_and_in_any_case():
    names = ["Asha Rao"]

    assert mask("This is Asha Rao", names) == "This is [name]"
    assert mask("asha here, come tomorrow", names) == "[name] here, come tomorrow"
    assert mask("Mrs RAO will take it", names) == "Mrs [name] will take it"


def test_a_name_inside_another_word_is_left_alone():
    assert mask("Asharam will be home", ["Asha"]) == "Asharam will be home"


def test_the_address_on_the_order_is_hidden_whole_or_in_part():
    places = ["12 Lake Road, Shanti Nagar", "City Mall", "Mumbai"]

    assert mask("Is it still coming to 12 Lake Road, Shanti Nagar?", places=places) == "Is it still coming to [address]?"
    assert mask("I have left Shanti Nagar", places=places) == "I have left [address]"
    assert mask("I am not in mumbai now", places=places) == "I am not in [address] now"
    assert mask("Leave it at the lake side shop", places=places) == "Leave it at the [address] side shop"


def test_a_house_number_inside_the_address_does_not_stop_the_address_being_hidden():
    assert mask("Send it to Plot 1234 Sector 5", places=["Plot 1234 Sector 5"]) == "Send it to [address]"


def test_blank_and_missing_details_are_ignored():
    assert mask("Come tomorrow", names=["", None], places=[None, "  "]) == "Come tomorrow"


def test_everything_at_once():
    masked = mask(
        "Asha here. Not at 12 Lake Road now, call 98765 43210 or mail asha@example.com. Order 778899.",
        names=["Asha Rao"],
        places=["12 Lake Road", "Mumbai"],
    )

    assert masked == "[name] here. Not at [address] now, call [phone] or mail [email]. Order [number]."


# Logs


@pytest.fixture
def log_and_what_it_wrote():
    """A logger whose only handler has the mask on it, and the text that handler wrote."""
    written = io.StringIO()
    handler = logging.StreamHandler(written)
    handler.addFilter(LogFilter())
    log = logging.getLogger("test_mask")
    log.handlers, log.propagate, log.level = [handler], False, logging.INFO
    yield log, written
    log.handlers = []


def test_a_log_line_goes_through_the_same_mask(log_and_what_it_wrote):
    log, written = log_and_what_it_wrote

    log.info("message from %s: call %s", "asha@example.com", "98765 43210")

    assert written.getvalue() == "message from [email]: call [phone]\n"


def test_the_error_report_under_a_log_line_is_masked_and_still_says_where_it_happened(log_and_what_it_wrote):
    log, written = log_and_what_it_wrote

    try:
        raise ValueError("could not save 'call 98765 43210 or asha@example.com, order 7781234'")
    except ValueError:
        log.exception("a step failed")

    report = written.getvalue()
    assert "ValueError: could not save 'call [phone] or [email], order [number]'" in report
    assert "98765" not in report and "asha@" not in report and "7781234" not in report
    assert 'test_mask.py", line' in report  # the file and line are kept, for whoever has to fix it
