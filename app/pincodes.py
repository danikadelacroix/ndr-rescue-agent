"""Asking the TMS whether the courier delivers to a pincode.

A yes is remembered, so a chat that reads the same address back twice asks the
TMS once. A no is asked again every time, in case the answer has changed.
"""

from app.tms import TmsClient, TmsRejected, TmsUnavailable

REMEMBER_AT_MOST = 10_000

# (TMS account, pincode) pairs the TMS has said yes to.
_served: set[tuple[str, str]] = set()


def is_served(client: TmsClient, pincode: str) -> bool | None:
    """True or False as the TMS says. None when it gave no clear answer.

    None must never be shown to a customer as "wrong pincode": nothing is known.
    """
    known = (client.tenant, pincode)
    if known in _served:
        return True
    try:
        answer = client.check_pincode(pincode)
    except (TmsRejected, TmsUnavailable):
        return None
    if not (answer.get("valid") and answer.get("serviceable")):
        return False
    if len(_served) >= REMEMBER_AT_MOST:
        _served.clear()
    _served.add(known)
    return True
