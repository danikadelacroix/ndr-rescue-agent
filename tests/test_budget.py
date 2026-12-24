"""The time one request may take, shared by everything in it that waits."""

import math

import pytest

from app import budget, config
from tests.threads import at_the_same_moment


def test_outside_a_request_there_is_no_limit():
    assert budget.seconds_left() == math.inf
    assert budget.give_up_at() == math.inf


def test_a_request_gets_the_time_in_the_setting_and_it_runs_down(fake_clock, monkeypatch):
    monkeypatch.setattr(config, "REQUEST_BUDGET_SECONDS", 50)

    with budget.for_request():
        assert budget.seconds_left() == 50
        fake_clock.sleep(20)
        assert budget.seconds_left() == 30
        assert budget.give_up_at() == fake_clock.now() + 30


def test_time_can_run_out_and_then_less_than_none_is_left(fake_clock, monkeypatch):
    monkeypatch.setattr(config, "REQUEST_BUDGET_SECONDS", 50)

    with budget.for_request():
        fake_clock.sleep(70)
        assert budget.seconds_left() == -20


def test_work_that_is_not_a_request_can_give_itself_a_budget_of_any_length(fake_clock):
    with budget.lasting(10):
        fake_clock.sleep(4)
        assert budget.seconds_left() == 6
        assert budget.give_up_at() == fake_clock.now() + 6

    assert budget.seconds_left() == math.inf


def test_the_budget_ends_with_the_request():
    with budget.for_request():
        pass

    assert budget.seconds_left() == math.inf


def test_the_budget_ends_even_when_the_request_fails():
    with pytest.raises(ZeroDivisionError):
        with budget.for_request():
            1 / 0

    assert budget.seconds_left() == math.inf


def test_a_budget_of_no_seconds_is_still_a_budget(monkeypatch):
    monkeypatch.setattr(config, "REQUEST_BUDGET_SECONDS", 0)

    with budget.for_request():
        assert budget.seconds_left() == 0


def test_a_budget_belongs_to_its_own_thread_so_background_work_has_none():
    with budget.for_request():
        seen_elsewhere = at_the_same_moment([budget.seconds_left])

    assert seen_elsewhere == [math.inf]
