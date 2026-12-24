"""Keeps each TMS API key under the TMS's limit of 30 calls a minute.

The TMS counts every call on a key, including failed ones and calls made by
someone else with the same key. Going over gets a 429 and a forced wait, so it
is cheaper to wait here first.
"""

import threading
from collections import deque

from app import clock

WINDOW_SECONDS = 60
# The TMS allows 30. We stop at 25, which leaves room for calls we did not make.
CALLS_PER_MINUTE = 25
# Background work (the poller) may use only this many of the 25, so a customer
# who is waiting for a reply never queues behind it.
BACKGROUND_CALLS_PER_MINUTE = 15


class RateLimiter:
    def __init__(self):
        self._lock = threading.Lock()
        self._sent = deque()  # when each call in the last minute was sent, oldest first
        self._paused_until = 0.0  # set when the TMS answers 429

    def wait_for_turn(self, give_up_at: float, background: bool = False) -> bool:
        """Wait until this key may send one more call, and count that call.

        Returns False, without counting anything, if the wait would run past
        give_up_at.
        """
        allowed = BACKGROUND_CALLS_PER_MINUTE if background else CALLS_PER_MINUTE
        while True:
            with self._lock:
                now = clock.now()
                while self._sent and self._sent[0] <= now - WINDOW_SECONDS:
                    self._sent.popleft()
                wait = self._seconds_until_free(now, allowed)
                if now + wait > give_up_at:
                    return False
                if wait == 0:
                    self._sent.append(now)
                    return True
            clock.sleep(wait)

    def _seconds_until_free(self, now: float, allowed: int) -> float:
        if now < self._paused_until:
            return self._paused_until - now
        if len(self._sent) < allowed:
            return 0
        # Too many calls in the last minute. Enough of the oldest must turn a
        # minute old to bring the count below the allowance; this is the last of them.
        must_expire = self._sent[len(self._sent) - allowed]
        return must_expire + WINDOW_SECONDS - now

    def pause(self, seconds: float) -> None:
        """The TMS answered 429: nothing more goes out on this key for this long."""
        with self._lock:
            self._paused_until = max(self._paused_until, clock.now() + seconds)


_limiters: dict[str, RateLimiter] = {}
_limiters_lock = threading.Lock()


def limiter_for(tenant: str) -> RateLimiter:
    """The one limiter for a TMS account, shared by everything that calls with its key.

    Looked up by the tenant name (a hash of the key), so this table never holds the key.
    """
    with _limiters_lock:
        if tenant not in _limiters:
            _limiters[tenant] = RateLimiter()
        return _limiters[tenant]
