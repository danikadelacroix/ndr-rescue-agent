"""Hiding personal details in text before it leaves the app.

The language model and the log files only ever see text that has been through
`mask`. It swaps each personal detail for a placeholder in square brackets:

    an email address                          [email]
    the address on the order, and any         [address]
      address typed in this chat
    the customer's name                       [name]
    a phone number, however it is typed       [phone]
    any other run of four or more digits      [number]

Short numbers stay, so "after 5 pm" and "the 24th" can still be read.
"""

import logging
import re
import traceback

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Eight or more digits, with spaces, dots, dashes or brackets between them.
PHONE = re.compile(r"\+?\(?\d(?:[\s().-]*\d){7,}")
LONG_NUMBER = re.compile(r"\d{4,}")  # a pincode, an order number, a card number


def mask(text: str, names: list[str] = (), places: list[str] = ()) -> str:
    """The text with every personal detail swapped for its placeholder.

    `names` are the customer's names. `places` are addresses and their parts.
    Both are matched as whole words, in any letter case.
    """
    text = EMAIL.sub("[email]", text)
    # Before the numbers, so the house number in an address is still there to be matched.
    for phrase in _pieces(places, shortest_word=4):
        text = _whole_words(phrase).sub("[address]", text)
    for phrase in _pieces(names, shortest_word=3):
        text = _whole_words(phrase).sub("[name]", text)
    text = PHONE.sub("[phone]", text)
    return LONG_NUMBER.sub("[number]", text)


def _pieces(phrases: list[str], shortest_word: int) -> list[str]:
    """Each phrase, each part of it between commas, and each of its longer words. Longest first.

    "12 Lake Road, Shanti Nagar" gives itself, "12 Lake Road", "Shanti Nagar",
    "Shanti", "Nagar", "Lake" and "Road", so a customer who types only part of
    the address still has that part hidden.
    """
    pieces = set()
    for phrase in phrases:
        if not phrase or not phrase.strip():
            continue
        pieces.add(phrase.strip())
        pieces.update(part.strip() for part in phrase.split(",") if part.strip())
        pieces.update(word for word in re.findall(r"\w+", phrase) if len(word) >= shortest_word and not word.isdigit())
    return sorted(pieces, key=len, reverse=True)


def _whole_words(phrase: str) -> re.Pattern:
    return re.compile(rf"(?<!\w){re.escape(phrase)}(?!\w)", re.IGNORECASE)


class LogFilter(logging.Filter):
    """Puts every log line through the mask before it is written, and the error report under it.

    A log line has no chat to take names and addresses from, so only emails,
    phone numbers and long numbers are hidden here. The app's own log lines
    never include what a customer wrote.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg, record.args = mask(record.getMessage()), None
        if record.exc_info:
            # The formatter prints exc_text as it is when it is already filled in.
            record.exc_text = _masked_error_report(record.exc_info)
        return True


def _masked_error_report(exc_info) -> str:
    lines = "".join(traceback.format_exception(*exc_info)).rstrip("\n").split("\n")
    # A line that names a file holds a path and a line number, never data. Every other line is masked.
    return "\n".join(line if line.startswith('  File "') else mask(line) for line in lines)
