"""Work that runs on a timer, outside any request.

One thread. It runs once as soon as the app starts, then every 30 seconds.
Each run does five jobs, in this order:

    the outbox       send the saved steps that have no clear answer yet
    follow up        for the chats nobody is typing in: confirm late what a
                     customer was promised, send the one reminder, and flag a
                     chat for the operations desk when the reminder got no reply
    new deliveries   read one page of the TMS's list of failed deliveries and
                     open a chat for each one that has none (app/poller.py)
    stored keys      delete the API keys that nothing needs any more
    the log file     empty the database's write-ahead log

The outbox goes first, so an answer it has just got from the TMS is passed on
to the customer in the same run. New deliveries come after both, so a customer
who is already waiting is served before anyone new is written to.
"""

import logging
import threading
from datetime import datetime

from app import conversation, db, keys, outbox, poller, tms

log = logging.getLogger(__name__)

SECONDS_BETWEEN_RUNS = 30

_stop = threading.Event()


def run_once(now: datetime | None = None) -> None:
    """One round of the five jobs. `now` is only ever passed by tests."""
    outbox.send_pending(tms.client_for, now)
    conversation.follow_up(now)
    poller.open_missing_chats()
    with db.transaction() as connection:
        keys.forget_unneeded(connection, now)
    db.empty_the_log()


def _run_until_stopped() -> None:
    while True:
        try:
            run_once()
        except Exception:
            # One bad run must not end the loop. The next run tries again.
            log.exception("background run failed")
        if _stop.wait(SECONDS_BETWEEN_RUNS):
            return


def start() -> None:
    _stop.clear()
    threading.Thread(target=_run_until_stopped, name="background", daemon=True).start()


def stop() -> None:
    _stop.set()
