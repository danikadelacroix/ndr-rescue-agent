"""Everything the app does with time: wait, and ask what the date and time are.

All of it goes through the functions here. Tests swap them for a pretend clock,
so a wait that takes a minute in real life takes no time in a test, and a test
about Sundays does not have to be run on a Saturday.
"""

import time
from datetime import datetime, timedelta, timezone

# Indian Standard Time is UTC + 5:30 all year. Every delivery date is an Indian date.
IST = timezone(timedelta(hours=5, minutes=30))


def now() -> float:
    """Seconds on a clock that only moves forward. Only the gap between two readings means anything."""
    return time.monotonic()


def sleep(seconds: float) -> None:
    time.sleep(seconds)


def ist_now() -> datetime:
    """The date and time in India right now."""
    return datetime.now(IST)
