"""Which language to answer a customer in.

A chat opens in the language recorded on the order. After that it follows the
customer: each message is answered in the language it was written in. A
message that gives no sign of its language, such as STOP or a pincode, leaves
the chat in the language it was already in.
"""

from app import extract
from app.tms import field

# English, Hindi in Roman letters, Hindi in Hindi script, Tamil in Tamil script.
LANGUAGES = ("en", "hinglish", "hi", "ta")
OTHER_NAMES = {"english": "en", "hindi": "hi", "tamil": "ta"}

# With no language on the order, the language most orders from that city carry.
CITY_LANGUAGE = {
    "chennai": "ta",
    "coimbatore": "ta",
    "delhi": "hi",
    "jaipur": "hi",
    "lucknow": "hi",
    "mumbai": "hi",
    "patna": "hi",
}

# Words that show Hindi typed in Roman letters. Words that are also English
# words or likely place names ("main", "do", "to", "par", "ya") are left out.
HINGLISH_WORDS = {
    "hai", "hain", "hoon", "tha", "thi", "nahi", "nahin", "nai", "haan", "ji",
    "aaj", "kal", "parso", "abhi", "subah", "dopahar", "shaam",
    "ko", "ka", "ki", "ke", "mein", "pe", "aur", "bhi", "agar", "liye", "saath", "sirf",
    "kya", "kyun", "kyu", "kab", "kaun", "kaise", "kis",
    "mujhe", "maine", "mera", "meri", "mere", "aap", "aapka", "aapki", "aapko", "hum", "yeh", "ye", "woh", "koi", "kuch",
    "chahiye", "karo", "kar", "karna", "karenge", "dijiye", "kijiye", "kripya", "bhejo", "bhej", "bhejna", "bhejein",
    "batayein", "likhein", "aao", "aana", "aaiye", "aayein", "jao", "lunga", "dunga", "gaya", "gayi", "diya", "raha", "rahi",
    "galat", "sahi", "theek", "thik", "wapas", "paas", "ghar", "pehle", "phir", "baar", "paise", "paisa", "nayi", "naya",
    "hoga", "hogi", "milega", "sakte", "sakta", "sakti",
    "tum", "tumhara", "ek", "accha", "achha", "bahut", "thoda", "jaldi", "baad", "kitna", "kahan", "yahan", "wahan",
    "apna", "apni", "sab", "lekin", "batao", "bolo", "suno", "bhai", "rahega", "chalega", "dena", "lena", "wala", "wali",
}  # fmt: skip

# Plain English words. Words that Hindi speakers also use every day ("order",
# "delivery", "cancel", "please", "yes", "ok") are left out: they say nothing.
ENGLISH_WORDS = {
    "the", "is", "are", "was", "were", "am", "my", "you", "your", "we", "our", "it", "this", "that", "these",
    "not", "dont", "didnt", "cant", "will", "would", "can", "could", "should", "have", "has", "had", "want", "need",
    "when", "what", "which", "where", "why", "how", "who", "there", "here",
    "today", "tomorrow", "morning", "afternoon", "evening",
    "come", "bring", "send", "with", "from", "and", "but", "because", "if", "for", "at", "on", "be", "been",
    "wrong", "never", "any", "or",
}  # fmt: skip


def of_text(text: str) -> str | None:
    """The language a message is written in. None if it gives no sign of one."""
    hindi_letters = sum("\u0900" <= char <= "\u097f" for char in text)
    tamil_letters = sum("\u0b80" <= char <= "\u0bff" for char in text)
    if hindi_letters or tamil_letters:
        return "hi" if hindi_letters >= tamil_letters else "ta"

    words = set(extract.normalise(text).split())
    if words & HINGLISH_WORDS:
        return "hinglish"
    if words & ENGLISH_WORDS:
        return "en"
    return None


def for_ndr(ndr: dict) -> str:
    """The language to open a chat in: the one on the order, else the city's usual one, else English."""
    given = (field(ndr, "customer", "preferred_language") or "").lower()
    given = OTHER_NAMES.get(given, given)
    if given in LANGUAGES:
        return given
    city = (field(ndr, "address", "city") or "").lower()
    return CITY_LANGUAGE.get(city, "en")
