"""The calendar the tests use.

One week in December 2026, and the moment every test starts at unless the test
moves the clock itself.
"""

from datetime import date, datetime

from app.clock import IST

MON, TUE, WED, THU, FRI, SAT, SUN = (date(2026, 12, day) for day in range(21, 28))
NEXT_MON, NEXT_TUE, NEXT_WED = (date(2026, 12, day) for day in range(28, 31))


def at(day: date, hour: int, minute: int = 0) -> datetime:
    """That day at that time, in India."""
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)


# Every test starts on a Wednesday morning: four days are open (Wed to Sat) and none is a Sunday.
START = at(WED, 10)
TODAY = WED.isoformat()
TOMORROW = THU.isoformat()
