"""How long one request may take in all.

A request that has to wait, for the TMS or for the model, must still answer
before its caller gives up. So the endpoint starts one budget for the whole
request, and everything inside it that waits asks how much is left.

The budget belongs to the thread that started it. A request runs on one thread
from start to end, so nothing has to hand it along. Work outside a request has
no budget unless it starts one of its own: the timer's read of the TMS's list
does, so that a slow TMS cannot hold up the timer's other jobs (app/poller.py).
"""

import math
import threading
from contextlib import contextmanager

from app import clock, config

_this_thread = threading.local()


@contextmanager
def lasting(seconds: float):
    """Everything done inside this block shares one time budget of this many seconds."""
    _this_thread.give_up_at = clock.now() + seconds
    try:
        yield
    finally:
        del _this_thread.give_up_at


def for_request():
    """The budget of one request to the app. Its length is a setting."""
    return lasting(config.REQUEST_BUDGET_SECONDS)


def give_up_at() -> float:
    """The moment this request must stop waiting. Never, when there is no request."""
    return getattr(_this_thread, "give_up_at", math.inf)


def seconds_left() -> float:
    """Below zero once the budget is spent."""
    return give_up_at() - clock.now()
