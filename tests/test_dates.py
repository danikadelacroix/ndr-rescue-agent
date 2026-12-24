"""The date rule. The week used: Mon 21 to Sun 27 Dec 2026, then Mon 28, Tue 29, Wed 30."""

from datetime import datetime, timedelta, timezone

import pytest

from app.dates import SLOTS, Proposal, open_options, propose, wanted_date
from tests.times import FRI, MON, NEXT_MON, NEXT_TUE, NEXT_WED, SAT, SUN, THU, TUE, WED, at

# From a day word to a date


def test_today_tomorrow_and_the_day_after_are_counted_from_today():
    assert wanted_date("today", WED) == WED
    assert wanted_date("tomorrow", WED) == THU
    assert wanted_date("day_after", WED) == FRI


def test_a_weekday_name_means_the_next_one_after_today():
    assert wanted_date("thursday", WED) == THU
    assert wanted_date("friday", WED) == FRI
    assert wanted_date("tuesday", WED) == NEXT_TUE
    assert wanted_date("wednesday", WED) == NEXT_WED  # never today: "today" is the word for that


# What can be booked right now


def test_on_a_wednesday_morning_four_days_are_open_with_three_slots_each():
    options = open_options(at(WED, 10))

    assert len(options) == 12
    assert options[0] == (WED, "morning")
    assert options[-1] == (SAT, "evening")


def test_a_slot_that_is_over_today_is_not_open():
    assert open_options(at(WED, 13))[0] == (WED, "afternoon")
    assert open_options(at(WED, 17))[0] == (WED, "evening")
    assert open_options(at(WED, 21))[0] == (THU, "morning")


def test_a_slot_closes_exactly_at_its_end_time():
    assert (WED, "morning") in open_options(at(WED, 11, 59))
    assert (WED, "morning") not in open_options(at(WED, 12, 0))


def test_a_sunday_is_never_open():
    days = {day for day, slot in open_options(at(THU, 10))}

    assert days == {THU, FRI, SAT}  # the fourth day is Sunday the 27th, and it is left out


def test_late_on_a_saturday_the_first_thing_open_is_monday_morning():
    assert open_options(at(SAT, 21))[0] == (NEXT_MON, "morning")


# What to offer for what was asked


def test_an_open_day_and_slot_is_offered_exactly_as_asked():
    assert propose(THU, "evening", at(WED, 10)) == Proposal(THU, "evening", None)
    assert propose(WED, "evening", at(WED, 10)) == Proposal(WED, "evening", None)
    assert propose(SAT, "morning", at(WED, 10)) == Proposal(SAT, "morning", None)  # the last day allowed


def test_a_sunday_becomes_the_monday_after_with_the_same_slot():
    # On a Friday "day after tomorrow" is a Sunday. On a Saturday "tomorrow" is.
    assert propose(SUN, "morning", at(FRI, 10)) == Proposal(NEXT_MON, "morning", "sunday")
    assert propose(SUN, "evening", at(SAT, 10)) == Proposal(NEXT_MON, "evening", "sunday")


def test_a_sunday_becomes_the_saturday_before_when_monday_is_too_far_ahead():
    assert propose(SUN, "afternoon", at(THU, 10)) == Proposal(SAT, "afternoon", "sunday")
    assert propose(SUN, "afternoon", at(WED, 10)) == Proposal(SAT, "afternoon", "sunday")


def test_asked_on_a_sunday_for_today_gets_monday():
    assert propose(SUN, "evening", at(SUN, 10)) == Proposal(NEXT_MON, "evening", "sunday")
    assert propose(SUN, "evening", at(SUN, 21)) == Proposal(NEXT_MON, "evening", "sunday")


def test_more_than_three_days_ahead_becomes_the_last_open_day():
    assert propose(NEXT_MON, "morning", at(WED, 10)) == Proposal(SAT, "morning", "too_far")
    # From Thursday the last of the four days is a Sunday, so the last open day is Saturday.
    assert propose(NEXT_TUE, "morning", at(THU, 10)) == Proposal(SAT, "morning", "too_far")


def test_a_slot_that_is_over_today_becomes_the_next_slot_today():
    assert propose(WED, "morning", at(WED, 13)) == Proposal(WED, "afternoon", "slot_over")
    assert propose(WED, "afternoon", at(WED, 16)) == Proposal(WED, "evening", "slot_over")
    assert propose(WED, "morning", at(WED, 17)) == Proposal(WED, "evening", "slot_over")


def test_after_the_last_slot_of_today_the_next_open_morning_is_offered():
    assert propose(WED, "evening", at(WED, 20, 30)) == Proposal(THU, "morning", "slot_over")
    assert propose(SAT, "evening", at(SAT, 20, 30)) == Proposal(NEXT_MON, "morning", "slot_over")  # Sunday is skipped


def test_a_day_that_has_gone_by_becomes_the_next_open_day_with_the_same_slot():
    assert propose(TUE, "evening", at(WED, 10)) == Proposal(WED, "evening", "date_gone")
    assert propose(TUE, "morning", at(WED, 13)) == Proposal(THU, "morning", "date_gone")  # this morning is over too


def test_today_is_the_date_in_india_not_the_date_in_utc():
    # 19:00 on Wednesday in UTC is already 00:30 on Thursday in India.
    now = datetime(2026, 12, 23, 19, 0, tzinfo=timezone.utc)

    assert open_options(now)[0] == (THU, "morning")  # in UTC it would still be Wednesday evening
    assert propose(WED, "evening", now) == Proposal(THU, "evening", "date_gone")  # Wednesday is yesterday


@pytest.mark.parametrize(
    "today, offered_for_tomorrow, offered_for_the_day_after",
    [
        (MON, TUE, WED),
        (TUE, WED, THU),
        (WED, THU, FRI),
        (THU, FRI, SAT),
        (FRI, SAT, NEXT_MON),  # the day after tomorrow is a Sunday
        (SAT, NEXT_MON, NEXT_MON),  # tomorrow is a Sunday
        (SUN, NEXT_MON, NEXT_TUE),
    ],
)
def test_tomorrow_and_the_day_after_on_every_day_of_the_week(today, offered_for_tomorrow, offered_for_the_day_after):
    now = at(today, 10)

    assert propose(wanted_date("tomorrow", today), "evening", now).day == offered_for_tomorrow
    assert propose(wanted_date("day_after", today), "evening", now).day == offered_for_the_day_after


def test_whatever_is_asked_the_offer_is_open_and_any_change_comes_with_a_reason():
    """Every day of the week, every hour, every slot, from two days ago to eight days ahead."""
    for today in (MON, TUE, WED, THU, FRI, SAT, SUN):
        for hour in range(24):
            now = at(today, hour)
            for days_ahead in range(-2, 9):
                for slot in SLOTS:
                    wanted = today + timedelta(days=days_ahead)

                    offer = propose(wanted, slot, now)

                    assert (offer.day, offer.slot) in open_options(now)
                    assert (offer.why_changed is None) == ((offer.day, offer.slot) == (wanted, slot))
