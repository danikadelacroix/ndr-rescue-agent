"""Finds the failed deliveries nobody has written to the customer about, and opens their chats.

The courier's TMS keeps the list of failed deliveries. On every run of the
timer (app/background.py) this reads one page of that list for the courier's
own account, and opens a chat for each delivery on the page that

    belongs to a brand in the pilot,
    has no chat yet for this failed attempt, and
    has not said STOP.

The next run reads the next page. After the last page it starts again from the
first, so a delivery that fails later is found on a later round.

A chat is opened with conversation.start, the same call the eval endpoint
makes. The first message, its language, the history and the reminder are
therefore the same whoever opened the chat.

Why a delivery never gets two chats from here:
    the TMS gives every failed attempt its own NDR id, and an id that has a
      chat is skipped. The chats are in the database, so this also holds
      after a restart
    only one pass runs at a time. One that starts while another is still
      running does nothing
"""

import logging
import threading

from app import budget, config, conversation, db, tms
from app.tms import TmsRejected, TmsUnavailable

log = logging.getLogger(__name__)

# How long one pass may wait on the TMS in all, tries and waits included. A
# slow TMS cannot hold up the timer's other jobs for longer than this.
SECONDS_FOR_ONE_PASS = 10
# The most chats one pass opens. The TMS sends at most this many deliveries on
# a page. If it ever sends more, the passes that follow open the rest.
MOST_CHATS_IN_ONE_PASS = 50

# The page the next pass reads. After a restart it is 1 again, which only
# means the round starts over early.
_next_page = 1
_one_at_a_time = threading.Lock()


def open_missing_chats() -> None:
    """One pass: read one page of the list and open the chats that are missing. Never raises.

    Does nothing unless the courier's own TMS key and at least one pilot brand are set.
    """
    if not (config.TMS_API_KEY and config.PILOT_BRANDS):
        return
    if not _one_at_a_time.acquire(blocking=False):
        return  # the pass before this one is still running
    try:
        with budget.lasting(SECONDS_FOR_ONE_PASS):
            _read_one_page()
    except Exception as error:
        # Only what kind of error it was. Its message could hold a line of someone's order.
        log.error("looking for new failed deliveries failed: %s", type(error).__name__)
    finally:
        _one_at_a_time.release()


def _read_one_page() -> None:
    global _next_page
    client = tms.client_for(config.TMS_API_KEY)
    try:
        answer = client.list_ndrs(_next_page)
    except TmsUnavailable:
        # No clear answer in the time allowed. The same page is read again on the next pass.
        log.warning("the list of failed deliveries could not be read this time")
        return
    except TmsRejected as refusal:
        # A clear no. Asking for the same page again would get the same answer.
        log.warning("the TMS refused to give the list of failed deliveries: %s", refusal.status)
        _next_page = 1
        return
    finally:
        client.close()

    deliveries = answer.get("data")
    opened, page_done = 0, True
    for ndr in deliveries if isinstance(deliveries, list) else []:
        if not _needs_a_chat(ndr):
            continue
        if opened == MOST_CHATS_IN_ONE_PASS:
            page_done = False  # more to open here than one pass may: read this page again
            break
        try:
            conversation.start(ndr, config.TMS_API_KEY)
            opened += 1
        except Exception as error:
            # One delivery that cannot be opened must not stop the others.
            log.error("a chat could not be opened for a failed delivery: %s", type(error).__name__)
    if opened:
        log.info("chats opened from page %s of the failed deliveries: %s", _next_page, opened)
    if page_done:
        _next_page = _page_after(_next_page, answer.get("next_page"))


def _needs_a_chat(ndr) -> bool:
    """Whether to write to the customer of this delivery now.

    The record is someone else's data, so each part is read with tms.field,
    which gives None for anything missing or of the wrong kind.
    """
    brand, ndr_id, awb = (tms.field(ndr, part) for part in ("brand", "ndr_id", "awb"))
    if not (brand and ndr_id and awb):
        return False  # not a record a chat could be opened for
    if brand.casefold() not in {name.casefold() for name in config.PILOT_BRANDS}:
        return False
    with db.transaction() as connection:
        # A chat for this failed attempt, whatever state it is in. Or a STOP on
        # this shipment: that holds for every later attempt too.
        known = connection.execute(
            "SELECT 1 FROM conversations"
            " WHERE tenant = ? AND (ndr_id = ? OR (awb = ? AND state = 'opted_out')) LIMIT 1",
            (tms.tenant_of(config.TMS_API_KEY), ndr_id, awb),
        ).fetchone()
    return known is None


def _page_after(page: int, next_page) -> int:
    """The page the TMS says comes next. The first page after the last one, or if what it says makes no sense."""
    if isinstance(next_page, int) and next_page > page:
        return next_page
    return 1
