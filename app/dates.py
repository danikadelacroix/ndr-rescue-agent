"""Which day and slot the assistant may offer for a new delivery attempt.

The courier takes a re-attempt for today or the next three days, never on a
Sunday, in one of three slots. Every date the assistant says or writes is
worked out here, in code, from the clock that is passed in.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.clock import IST

SLOTS = ("morning", "afternoon", "evening")
# The hour of the day, in India, at which each slot is over. The courier gives
# no hours for its slots, so these are ours.
SLOT_ENDS_AT = {"morning": 12, "afternoon": 16, "evening": 20}
DAYS_AHEAD_ALLOWED = 3
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
SUNDAY = 6  # date.weekday() counts from Monday as 0


@dataclass(frozen=True)
class Proposal:
    day: date
    slot: str
    why_changed: str | None = None  # None: exactly what was asked for. Or: sunday, too_far, slot_over, date_gone.


def wanted_date(day_word: str, today: date) -> date:
    """Turn a day word into a date. A day word is today, tomorrow, day_after or a weekday name."""
    if day_word in WEEKDAYS:
        # The next one after today, so 1 to 7 days ahead. For today itself people say "today".
        days_ahead = (WEEKDAYS.index(day_word) - today.weekday() - 1) % 7 + 1
    else:
        days_ahead = {"today": 0, "tomorrow": 1, "day_after": 2}[day_word]
    return today + timedelta(days=days_ahead)


def open_options(now: datetime) -> list[tuple[date, str]]:
    """Every day and slot that can be booked right now, earliest first."""
    now = now.astimezone(IST)
    options = []
    for days_ahead in range(DAYS_AHEAD_ALLOWED + 1):
        day = now.date() + timedelta(days=days_ahead)
        if day.weekday() == SUNDAY:
            continue
        for slot in SLOTS:
            over_for_today = days_ahead == 0 and now.hour >= SLOT_ENDS_AT[slot]
            if not over_for_today:
                options.append((day, slot))
    return options


def propose(wanted: date, slot: str, now: datetime) -> Proposal:
    """What to offer for the day and slot the customer asked for.

    If that is open, exactly that. If not, the nearest thing that is open, and
    the reason, so the assistant can say why and ask. Nothing is changed silently.
    """
    options = open_options(now)
    today = now.astimezone(IST).date()

    if (wanted, slot) in options:
        return Proposal(wanted, slot)

    if wanted == today and today.weekday() != SUNDAY:
        # The day is fine and only the slot is over: offer the earliest thing still open.
        day, next_slot = options[0]
        return Proposal(day, next_slot, "slot_over")

    # The day is the problem. Keep the slot and move the day: to the first open
    # day after it, or if there is none, to the last open day before it.
    days_with_this_slot = [day for day, open_slot in options if open_slot == slot]
    later = [day for day in days_with_this_slot if day > wanted]
    day = later[0] if later else days_with_this_slot[-1]
    if wanted < today:
        why = "date_gone"
    elif wanted.weekday() == SUNDAY:
        why = "sunday"
    else:
        why = "too_far"
    return Proposal(day, slot, why)
