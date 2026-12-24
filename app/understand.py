"""Working out what one customer message means.

`understand` turns a message into one intent plus whatever it found in it: a
day, a slot, an address, a pincode. It reads the text only and knows nothing
about the chat it came from, so the same message always means the same thing.
What to do about it is decided in app/policy.py.

The checks run in a fixed order, the safest first:
    1. the STOP command
    2. a yes or a no that is the whole message
    3. words that rule out a booking: a discount or money-back demand, a refusal
    4. things with a fixed shape: an address, or exactly one day and one slot
    5. plain word lists for the rest: rudeness, paying online
    6. a day, a slot, a pincode or a landmark sent on its own
Whatever passes all of them is "unclear".

Some of these reads are sure: the message has a fixed shape, such as STOP, a
yes, an address, or one day and one slot. The others come from a word list
and are marked not sure. Word lists miss new phrasings and cannot tell "I
want a refund" from "I do not want a refund", so a language model gets to
read a message that is not sure (app/reader.py). When the model cannot be
used, the read made here stands.
"""

from dataclasses import dataclass, field

from app import extract

INTENTS = (
    "opt_out",  # stop messaging me
    "yes",
    "no",
    "reattempt",  # deliver again: a day, a slot or both
    "address",  # a new address
    "pincode",  # a pincode on its own
    "landmark",  # a landmark on its own
    "address_wanted",  # wants another address and has not sent one that can be read. Never set in this file
    "prepaid",  # wants to pay online
    "refuse",  # did not order it, or no longer wants it
    "demand",  # wants a discount or money back first
    "abuse",
    "off_topic",  # about something else altogether
    "unclear",
)

# A day on its own, or a slot on its own, is taken as an answer only in a
# message of at most this many words. "Evening please" is one. "What is the
# weather like today?" is not a request for today.
LONE_DAY_OR_SLOT_WORD_LIMIT = 3
# A number among more words than this may be a pincode or may be something else: "I paid 1500 already".
LONE_PINCODE_WORD_LIMIT = 4


@dataclass(frozen=True)
class Understanding:
    intent: str
    day_word: str | None = None
    slot: str | None = None
    address: extract.Address | None = None
    pincode: str | None = None  # sent on its own, exactly as typed
    landmark: str | None = None  # sent on its own
    refusal: str | None = None  # not_ordered or not_wanted
    unreadable: bool = False  # address_wanted only: an address was sent, and it could not be read
    # False when the intent comes from a word list and not from a fixed shape.
    sure: bool = field(default=True, compare=False)


def _phrases(*phrases: str) -> tuple[tuple[str, ...], ...]:
    """Each phrase as a tuple of plain words, ready to be matched against a message."""
    return tuple(tuple(_plain(word) for word in phrase.split()) for phrase in phrases)


def _plain(word: str) -> str:
    star = "*" if word.endswith("*") else ""
    return extract.normalise(word.rstrip("*")) + star


# A star means "any word that starts this way": "idiot*" matches "idiots".
# Tamil joins its endings onto the word, so most Tamil entries carry one, and
# the star sits before the dot that ends a bare word: an ending replaces that dot.

STOP_COMMANDS = ("stop", "unsubscribe")
POLITE_OPENERS = ("please", "pls", "plz", "kindly", "ok", "okay")
# What should stop: "stop messaging me", "stop sms bhejna".
ABOUT_MESSAGES = {"message", "messages", "messaging", "msg", "msgs", "sms", "text", "texts", "texting"}
ABOUT_MESSAGES |= {"sending", "calling", "calls", "contacting", "bhejna", "bhejo", "मैसेज", "संदेश"}
DO_NOT_MESSAGE = _phrases(
    "dont message", "do not message", "dont text", "do not text", "no more messages",
    "message mat", "msg mat", "message band", "sms band",
    "मैसेज मत", "संदेश मत", "मैसेज बंद", "संदेश बंद",
    "மெசேஜ் அனுப்ப வேண்டாம்", "செய்தி அனுப்ப வேண்டாம்",
)  # fmt: skip

ABUSE = _phrases(
    "idiot*", "useless", "stupid", "fool*", "go to hell", "shut up", "pathetic", "leave me alone", "wasting my time",
    "pagal", "bekaar", "bekar", "bewakoof", "bevkoof", "bakwas", "ghatiya", "dimaag mat khao", "dimag mat khao",
    "pareshan mat", "tang mat",
    "बेकार", "पागल", "बेवकूफ*", "बकवास", "घटिया", "परेशान मत", "तंग मत", "दिमाग मत",
    "பயனற்ற*", "முட்டாள*", "தொல்லை*",
)  # fmt: skip

# Wants the price cut or money back before accepting. Never promised, never booked on.
DEMANDS = _phrases(
    "discount*", "refund*", "cashback", "money back", "free delivery", "coupon*", "compensation",
    "chhoot", "chhut", "paise wapas", "paisa wapas",
    "छूट", "डिस्काउंट", "रिफंड", "पैसे वापस", "पैसा वापस",
    "தள்ளுபடி*", "ரீஃபண்ட*", "டிஸ்கவுண்ட*",
)  # fmt: skip

NOT_ORDERED = _phrases(
    "never ordered", "not ordered", "did not order", "didnt order", "have not ordered", "havent ordered", "not my order",
    "order nahi kiya", "order nahin kiya", "order hi nahi kiya", "order hi nahin kiya", "nahi mangwaya", "nahi mangaya",
    "ऑर्डर नहीं किया", "नहीं मंगाया", "नहीं मंगवाया",
    "ஆர்டர் செய்யவில்லை",
)  # fmt: skip
SEND_IT_BACK = _phrases(
    "cancel", "return it", "return this", "return the", "return my", "send it back", "take it back",
    "wapas le jao", "wapas le lo", "wapas bhej do", "wapas kar do", "return kar do",
    "रद्द", "कैंसिल", "वापस ले", "वापस भेज", "वापस कर",
    "ரத்து", "கேன்சல்", "திருப்பி அனுப்ப*",
)  # fmt: skip
DO_NOT_WANT = _phrases(
    "dont want", "do not want", "not interested", "no longer want", "dont need", "do not need",
    "nahi chahiye", "nahin chahiye", "nai chahiye",
    "नहीं चाहिए",
    "வேண்டாம்",
)  # fmt: skip

PAY_ONLINE = _phrases(
    "pay online", "pay it online", "paying online", "online pay", "online payment", "payment online", "payment link",
    "upi", "gpay", "phonepe", "paytm", "google pay", "prepaid", "net banking", "netbanking",
    "debit card", "credit card", "pay by card",
    "ऑनलाइन भुगतान", "ऑनलाइन पेमेंट", "ऑनलाइन पे", "यूपीआई",
    "ஆன்லைன* செலுத்த*", "ஆன்லைன* பணம்", "ஆன்லைன* பேமெண்ட*", "யுபிஐ",
)  # fmt: skip


def understand(text: str) -> Understanding:
    """What this one message means. See the order of the checks at the top of the file."""
    words = extract.normalise(text).split()

    # 1. The STOP command. Rudeness that only looks like it is not an opt-out.
    stop = _stop_request(text)
    if stop == "sure":
        return Understanding("opt_out")
    if stop == "maybe" and not _mentions(ABUSE, words):
        return Understanding("opt_out", sure=False)

    # 2. A yes or a no, only when it is the whole message.
    if extract.is_yes(text):
        return Understanding("yes")
    if extract.is_no(text):
        return Understanding("no")

    # 3. Words that rule out a booking, whatever else the message holds.
    if _mentions(DEMANDS, words):
        return Understanding("demand", sure=False)
    if _mentions(NOT_ORDERED, words):
        return Understanding("refuse", refusal="not_ordered", sure=False)
    # "I do not want it tomorrow" is about the day, not about the order.
    does_not_want_it = _mentions(DO_NOT_WANT, words) and not extract.mentions_day_or_slot(text)
    if _mentions(SEND_IT_BACK, words) or does_not_want_it:
        return Understanding("refuse", refusal="not_wanted", sure=False)

    # 4. Things with a fixed shape.
    address = extract.find_address(text)
    if address is not None:
        # A day and slot beside an address count only as a pair, and only outside the address itself.
        day_word, slot = extract.find_day_and_slot(address.rest)
        if not (day_word and slot):
            day_word = slot = None
        return Understanding("address", day_word, slot, address)
    day_word, slot = extract.find_day_and_slot(text)
    if day_word and slot:
        return Understanding("reattempt", day_word, slot)

    # 5. Plain word lists.
    if _mentions(ABUSE, words):
        return Understanding("abuse", sure=False)
    if _mentions(PAY_ONLINE, words):
        return Understanding("prepaid", sure=False)

    # 6. One part sent on its own.
    if (day_word or slot) and len(words) <= LONE_DAY_OR_SLOT_WORD_LIMIT:
        return Understanding("reattempt", day_word, slot)
    pincode = extract.find_pincode(text)
    if pincode is not None:
        return Understanding("pincode", pincode=pincode, sure=len(words) <= LONE_PINCODE_WORD_LIMIT)
    landmark = extract.find_landmark(text)
    if landmark is not None:
        return Understanding("landmark", landmark=landmark)

    return Understanding("unclear", sure=False)


def _stop_request(text: str) -> str | None:
    """Whether the message asks for the messages to stop: "sure", "maybe" or None.

    "sure" is the command itself: STOP alone, or stop followed by what should
    stop ("stop messaging me"). "maybe" is a message that opens with stop, or
    says do not message me in other words. Stop anywhere else is only a word:
    "near the bus stop", "stop wasting my time".
    """
    all_clauses = extract.clauses(text)
    for position, words in enumerate(all_clauses):
        while words and words[0] in POLITE_OPENERS:
            words = words[1:]
        if not words or words[0] not in STOP_COMMANDS:
            continue
        if len(all_clauses) == 1 and len(words) == 1:
            return "sure"
        if ABOUT_MESSAGES.intersection(words[1:4]):
            return "sure"
        if position == 0:
            return "maybe"
    if _mentions(DO_NOT_MESSAGE, extract.normalise(text).split()):
        return "maybe"
    return None


def _mentions(phrases: tuple[tuple[str, ...], ...], words: list[str]) -> bool:
    """True if any of the phrases is in the words: whole words, side by side, in order."""
    for phrase in phrases:
        for start in range(len(words) - len(phrase) + 1):
            if all(_matches(wanted, word) for wanted, word in zip(phrase, words[start:])):
                return True
    return False


def _matches(wanted: str, word: str) -> bool:
    if wanted.endswith("*"):
        return word.startswith(wanted[:-1])
    return word == wanted
