"""Client for the courier's TMS (transport management system) API.

What the TMS does that this file has to cope with:
- it allows 30 calls a minute per key and answers 429 beyond that
- some calls fail with a 500 for no reason
- it can carry out a write and then lose the answer
"""

import hashlib
from urllib.parse import quote

import httpx2

from app import budget, clock, config
from app.limiter import limiter_for

MAX_ATTEMPTS = 5
RETRY_PAUSE_SECONDS = 0.5
# How long one try may wait on the TMS: to connect, and then for each part of the answer.
CONNECT_SECONDS = 3.0
ANSWER_SECONDS = 8.0


class TmsRejected(Exception):
    """The TMS understood the request and refused it (a 4xx). Sending it again will not help."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code


class TmsUnavailable(Exception):
    """No clear answer from the TMS within the tries or the time allowed."""


def tenant_of(api_key: str) -> str:
    """A short name for the TMS account behind an API key. The key cannot be worked back from it."""
    return hashlib.sha256(api_key.encode()).hexdigest()[:16]


class TmsClient:
    def __init__(self, base_url: str, api_key: str, transport: httpx2.BaseTransport | None = None):
        self.api_key = api_key
        self.tenant = tenant_of(api_key)
        self._http = httpx2.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx2.Timeout(ANSWER_SECONDS, connect=CONNECT_SECONDS),
            transport=transport,
        )
        self._limiter = limiter_for(self.tenant)

    def close(self) -> None:
        self._http.close()

    def find_ndr(self, awb: str) -> dict | None:
        """The failed-delivery record for one shipment, or None if there is none.

        What comes back is checked against the AWB that was asked for. Asked
        with an empty AWB, the TMS answers with every failed delivery it has.
        """
        if not awb.strip():
            return None
        records = self._call("GET", "/v1/ndr", params={"awb": awb}).get("data")
        for record in records if isinstance(records, list) else []:
            if field(record, "awb") == awb:
                return record
        return None

    def list_ndrs(self, page: int, status: str = "open") -> dict:
        """One page of failed deliveries. `next_page` in the answer is None on the last page."""
        return self._call("GET", "/v1/ndr", background=True, params={"status": status, "page": page, "per_page": 50})

    def check_pincode(self, pincode: str) -> dict:
        """Whether a pincode is real ("valid") and delivered to ("serviceable")."""
        try:
            return self._call("GET", f"/v1/pincodes/{quote(pincode, safe='')}")
        except TmsRejected as refusal:
            if refusal.status == 404:  # the TMS answers 404 for anything that is not a number
                return {"pincode": pincode, "valid": False, "serviceable": False}
            raise

    def write(self, awb: str, action: str, payload: dict, idempotency_key: str) -> dict:
        """Change a shipment. `action` is reattempt, address, payment-mode, rto or opt-out.

        Safe to send again with the same key: the TMS acts once and repeats its
        first answer.
        """
        return self._call(
            "POST",
            f"/v1/shipments/{quote(awb, safe='')}/{action}",
            json=payload,
            headers={"Idempotency-Key": idempotency_key},
        )

    def _call(self, method: str, path: str, background: bool = False, **kwargs) -> dict:
        """Send one request, and send it again while the answer is unclear.

        Clear answers: a 2xx with a readable body (returned) and a 4xx (raised
        as TmsRejected, never sent again). Everything else is unclear: a
        timeout, a dropped connection, a 5xx or a 429 says nothing about
        whether the TMS acted. Writes carry an idempotency key, so sending the
        same one again cannot act twice.

        It stops when this call's own time is up, or the time of the request
        it is part of, whichever comes first.
        """
        give_up_at = min(clock.now() + config.TMS_CALL_BUDGET_SECONDS, budget.give_up_at())
        for attempt in range(MAX_ATTEMPTS):
            if attempt > 1:
                # The first resend is immediate. After that, wait a little longer each time.
                clock.sleep(RETRY_PAUSE_SECONDS * (attempt - 1))
            if not self._limiter.wait_for_turn(give_up_at, background):
                break
            try:
                response = self._http.request(method, path, timeout=_time_for_one_try(give_up_at), **kwargs)
            except httpx2.TransportError:
                continue
            status = response.status_code
            if status == 429:
                # Over the limit. The TMS says how many seconds to stay quiet.
                self._limiter.pause(_retry_after_seconds(response))
            elif status >= 500:
                continue
            elif status >= 400:
                raise TmsRejected(status, *_error_code_and_message(response))
            else:
                try:
                    body = response.json()
                except ValueError:
                    continue
                if isinstance(body, dict):  # every answer of this API is a JSON object. Anything else is not one
                    return body
        raise TmsUnavailable(f"{method} {path}: no clear answer")


def client_for(api_key: str) -> TmsClient:
    """A client for the TMS this app is set up to talk to."""
    return TmsClient(config.TMS_BASE_URL, api_key)


def field(record, *path) -> str | None:
    """One piece of text from a record the TMS sent, such as field(ndr, "customer", "name").

    None if it is missing, empty or not text. The records are someone else's
    data, so nothing that reads them through here depends on their shape.
    """
    for step in path:
        try:
            record = record[step]
        except (KeyError, IndexError, TypeError):
            return None
    if isinstance(record, int) and not isinstance(record, bool):
        record = str(record)  # an id may come as a number
    if not isinstance(record, str):
        return None
    return record.strip() or None


def _time_for_one_try(give_up_at: float) -> httpx2.Timeout:
    """The usual waits for one try, or the time that is left if that is less."""
    left = max(give_up_at - clock.now(), 0.1)
    return httpx2.Timeout(min(ANSWER_SECONDS, left), connect=min(CONNECT_SECONDS, left))


def _retry_after_seconds(response: httpx2.Response) -> float:
    try:
        return float(response.headers["retry-after"])
    except (KeyError, ValueError):
        return 1.0


def _error_code_and_message(response: httpx2.Response) -> tuple[str, str]:
    try:
        error = response.json()["error"]
        return str(error["code"]), str(error["message"])
    except (ValueError, KeyError, TypeError):
        return "", ""
