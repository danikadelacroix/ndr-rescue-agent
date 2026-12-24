"""Reading fixed things out of a customer's message: a day, a slot, a yes or
a no, a pincode, an address.

Plain word lists and string handling, in English, Hinglish, Hindi and Tamil.
No model is involved, so the same message always reads the same way.
"""

import re
import unicodedata
from dataclasses import dataclass, field

# What customers call each day. On the left is the day word the rest of the app uses.
DAY_PHRASES = {
    "today": ("today", "aaj", "आज", "இன்று"),
    "tomorrow": ("tomorrow", "kal", "कल", "நாளை", "நாளைக்கு"),
    "day_after": ("day after tomorrow", "day after", "parso", "parson", "परसों", "நாளை மறுநாள்"),
    "monday": ("monday", "somvar", "somwar", "सोमवार", "திங்கள்", "திங்கட்கிழமை"),
    "tuesday": ("tuesday", "mangalvar", "mangalwar", "मंगलवार", "செவ்வாய்", "செவ்வாய்க்கிழமை"),
    "wednesday": ("wednesday", "budhvar", "budhwar", "बुधवार", "புதன்", "புதன்கிழமை"),
    "thursday": ("thursday", "guruvar", "guruwar", "गुरुवार", "வியாழன்", "வியாழக்கிழமை"),
    "friday": ("friday", "shukravar", "shukrawar", "शुक्रवार", "வெள்ளி", "வெள்ளிக்கிழமை"),
    "saturday": ("saturday", "shanivar", "shaniwar", "शनिवार", "சனி", "சனிக்கிழமை"),
    "sunday": ("sunday", "ravivar", "raviwar", "itwar", "रविवार", "इतवार", "ஞாயிறு", "ஞாயிற்றுக்கிழமை"),
}
# The three slots, named as the courier's TMS names them.
SLOT_PHRASES = {
    "morning": ("morning", "subah", "subha", "सुबह", "காலை", "காலையில்"),
    "afternoon": ("afternoon", "dopahar", "dopeher", "दोपहर", "மதியம்"),
    "evening": ("evening", "shaam", "sham", "शाम", "மாலை", "மாலையில்"),
}
NEGATIONS = {"not", "no", "dont", "cant", "cannot", "wont", "never"}
NEGATIONS |= {"nahi", "nahin", "nai", "mat", "नहीं", "मत", "இல்லை", "வேண்டாம்"}

# A yes or a no counts only when it is the whole message.
YES = ("yes", "yes correct", "correct", "yes it is correct", "yes that is correct", "right", "ok", "okay")
YES += ("haan", "han", "haan sahi hai", "sahi hai", "haan ji", "ji haan", "theek hai", "thik hai")
YES += ("हाँ", "हां", "हाँ सही है", "हां सही है", "सही है", "जी हाँ", "जी हां", "ठीक है")
YES += ("ஆம்", "ஆம் சரி", "சரி", "ஆமாம்")
NO = ("no", "no wrong", "wrong", "not correct", "incorrect", "no it is wrong")
NO += ("nahi", "nahin", "nahi galat hai", "galat hai", "galat")
NO += ("नहीं", "नहीं गलत है", "गलत है", "गलत")
NO += ("இல்லை", "இல்லை தவறு", "தவறு")

CLAUSE_END = re.compile(r"[,.;:!?।\n]+")


def normalise(text: str) -> str:
    """Lower case, no punctuation, single spaces: "Yes, correct!" becomes "yes correct".

    Letters, digits and the vowel signs of Hindi and Tamil are kept, so a word
    in those scripts stays in one piece. An apostrophe is dropped ("don't"
    becomes "dont"). Everything else becomes a space.
    """
    kept = []
    for char in unicodedata.normalize("NFC", text).lower():
        kind = unicodedata.category(char)  # L is a letter, M a vowel sign or other mark, N a digit
        if kind[0] in "LMN":
            kept.append(char)
        elif char not in "'’" and kind != "Cf":  # Cf: invisible joining characters
            kept.append(" ")
    return " ".join("".join(kept).split())


def clauses(text: str) -> list[list[str]]:
    """The message cut at its punctuation, each piece as a list of plain words."""
    pieces = (normalise(piece).split() for piece in CLAUSE_END.split(text))
    return [words for words in pieces if words]


# Every phrase above as a tuple of plain words, pointing at what it means.
_MEANINGS = {
    tuple(normalise(phrase).split()): meaning
    for table in (DAY_PHRASES, SLOT_PHRASES)
    for meaning, phrases in table.items()
    for phrase in phrases
}
_LONGEST_PHRASE = max(len(words) for words in _MEANINGS)


def find_day_and_slot(text: str) -> tuple[str | None, str | None]:
    """The day word and the slot a message asks for. Each is None unless the message is clear about it.

    Clear means it names exactly one. A clause with a "not" in it is skipped,
    so "not tomorrow morning" asks for nothing, and "I was not home today,
    come tomorrow evening" asks for tomorrow evening.
    """
    days, slots = set(), set()
    for words in clauses(text):
        if NEGATIONS.intersection(words):
            continue
        for meaning in _meanings_in(words):
            (slots if meaning in SLOT_PHRASES else days).add(meaning)
    day = days.pop() if len(days) == 1 else None
    slot = slots.pop() if len(slots) == 1 else None
    return day, slot


def mentions_day_or_slot(text: str) -> bool:
    """True if the message has any day word or slot word in it, even after a "not"."""
    return any(_meanings_in(words) for words in clauses(text))


def _meanings_in(words: list[str]) -> list[str]:
    """What each known phrase in the words means.

    The longest phrase wins, so "day after tomorrow" is not also read as "tomorrow".
    """
    found = []
    position = 0
    while position < len(words):
        for length in range(_LONGEST_PHRASE, 0, -1):
            meaning = _MEANINGS.get(tuple(words[position : position + length]))
            if meaning is not None:
                found.append(meaning)
                position += length
                break
        else:
            position += 1
    return found


_YES = {normalise(phrase) for phrase in YES}
_NO = {normalise(phrase) for phrase in NO}


def is_yes(text: str) -> bool:
    return normalise(text) in _YES


def is_no(text: str) -> bool:
    return normalise(text) in _NO


# Pincodes and addresses


@dataclass
class Address:
    line1: str
    landmark: str | None
    pincode: str | None  # exactly as typed, so it may be the wrong length: check it with is_valid_pincode
    # The message without the address: what came before it and after it.
    rest: str = field(default="", compare=False)


# Some languages put the landmark's marker first ("near City Mall"), others last ("City Mall ke paas").
LANDMARK_MARKER_FIRST = ("near", "nearby", "landmark")
LANDMARK_MARKER_LAST = ("ke paas", "ke pass", "के पास", "அருகில்")
# The word in front of the pincode, with the commas and spaces around it: ", pincode ".
PINCODE_LABEL = re.compile(r"[\s,]*(?:\b(?:pin\s*code|pin|पिन\s*कोड|पिन|பின்கோடு))?[\s:,.-]*$", re.IGNORECASE)
SENTENCE_END = re.compile(r"[.।!?]\s+")
# Words that only introduce the address: "It is ...", "Full address: ...", "पता: ...".
LEAD_IN = re.compile(
    r"^(?:(?:the|my|correct|full|new)\s+)*(?:it\s+is|it's|its|address(?:\s+is)?|पता|முகவரி)(?=[\s:-])[\s:-]*",
    re.IGNORECASE,
)
# A pincode, or a slip of one: four to eight digits. Longer runs are phone numbers.
PINCODE_LIKE = re.compile(r"(?<![0-9])[0-9]{4,8}(?![0-9])")
# Ten or more digits, however they are spaced, are a phone number: "98765 43210" holds no pincode.
PHONE_LIKE = re.compile(r"\+?\(?[0-9](?:[\s().-]*[0-9]){9,}")

# Words that make a message read like an address even when it cannot be split
# into line 1 and pincode.
PLACE_WORDS = set(
    "flat apartment apartments society colony nagar road street lane gali galli sector block floor plot layout "
    "chowk marg tower building residency enclave vihar mohalla manzil makan makaan "
    "फ्लैट अपार्टमेंट सोसाइटी कॉलोनी नगर रोड सड़क गली सेक्टर ब्लॉक मंजिल मंज़िल प्लॉट चौक मार्ग मोहल्ला मकान "
    "தெரு நகர் சாலை வீதி காலனி மாடி குடியிருப்பு பிளாட்".split()
)
# With a number straight after them these make an address too: "house 22", "door no 5".
NUMBERED_WORDS = PLACE_WORDS | {"house", "hno", "door", "room", "shop", "ward", "wing", "phase", "cross"}
NUMBER_LABELS = {"no", "number", "num", "नंबर", "எண்"}


def find_pincode(text: str) -> str | None:
    """The number the customer gave as a pincode, exactly as typed: the last run of four to eight digits.

    Not only six, so that a pincode with a digit missing or a digit too many
    is still seen as the pincode and can be refused. House numbers are shorter
    and phone numbers are longer.
    """
    run = _last_pincode_like(text)
    return run.group() if run else None


def is_valid_pincode(pincode: str) -> bool:
    """Six digits and nothing else. A wrong one is never padded or trimmed into shape."""
    return re.fullmatch(r"[0-9]{6}", pincode) is not None


def find_address(text: str) -> Address | None:
    """Split an address message into line 1, landmark and pincode, each exactly as typed.

    "The address is wrong. It is 12 Rose Villa, MG Road, near City Mall, pincode 560001"
    gives line 1 "12 Rose Villa, MG Road", landmark "City Mall" and pincode "560001".
    None if the message does not look like an address.
    """
    run = _last_pincode_like(text)
    head = text if run is None else PINCODE_LABEL.sub("", text[: run.start()], count=1)
    head = head.rstrip()
    body = LEAD_IN.sub("", _without_opening_sentences(head).strip())
    parts = [part.strip() for part in body.split(",") if part.strip()]

    landmark = None
    for part in parts:
        landmark = _landmark_in(part)
        if landmark:
            parts.remove(part)
            break
    line1 = ", ".join(parts)

    has_number = any(char.isdigit() for char in line1)
    if run is None:
        # With no pincode, only a house number and a landmark together make it an address.
        looks_like_an_address = has_number and landmark is not None
    else:
        # "Sorry, it is 560001" has a pincode and no address. An address has a
        # house or street number in line 1, or a landmark beside it.
        looks_like_an_address = bool(line1) and (has_number or landmark is not None)
    if not looks_like_an_address:
        return None

    before = head[: len(head) - len(body)]
    after = text[run.end() :] if run else ""
    return Address(line1, landmark, run.group() if run else None, f"{before} {after}".strip())


def looks_like_address(text: str) -> bool:
    """True if the message reads like an address, whether or not find_address can split it.

    That is: one find_address can read, or two address words in one message
    ("Sunrise Apartments, MG Road"), or a number beside an address word
    ("house 22", "3rd floor", "12 Lake Road"). A street or an area named on
    its own is not an address.
    """
    if find_address(text) is not None:
        return True
    words = normalise(text).split()
    if len(PLACE_WORDS.intersection(words)) >= 2:
        return True
    for position, word in enumerate(words):
        if not any(char.isdigit() for char in word):
            continue
        before = [earlier for earlier in words[max(0, position - 2) : position] if earlier not in NUMBER_LABELS]
        after = words[position + 1 : position + 3]
        if (before and before[-1] in NUMBERED_WORDS) or PLACE_WORDS.intersection(after):
            return True
    return False


def find_landmark(text: str) -> str | None:
    """The landmark, when the whole message is one: "near City Mall" gives "City Mall"."""
    return _landmark_in(text.strip(" .,!\u0964"))


def _last_pincode_like(text: str) -> re.Match | None:
    phones = [phone.span() for phone in PHONE_LIKE.finditer(text)]
    runs = [run for run in PINCODE_LIKE.finditer(text) if not any(start <= run.start() < end for start, end in phones)]
    return runs[-1] if runs else None


def _without_opening_sentences(text: str) -> str:
    """Drop opening sentences such as "The address is wrong." A sentence with a number in it is kept."""
    while True:
        end = SENTENCE_END.search(text)
        if end is None or not text[end.end() :].strip():
            return text
        if any(char.isdigit() for char in text[: end.start()]):
            return text
        text = text[end.end() :]


def _landmark_in(part: str) -> str | None:
    """The landmark in one piece of an address, without its marker word. None if the piece has no marker."""
    lowered = part.lower()
    for marker in LANDMARK_MARKER_FIRST:
        next_char = lowered[len(marker) : len(marker) + 1]
        if lowered.startswith(marker) and next_char and not next_char.isalpha():
            return part[len(marker) :].strip(" :-") or None
    for marker in LANDMARK_MARKER_LAST:
        if lowered.endswith(" " + marker):
            return part[: -len(marker)].strip() or None
    return None
