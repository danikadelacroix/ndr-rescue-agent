"""A stand-in for the courier's TMS, used only in tests.

It copies what the real practice TMS was seen to do: the same paths, the same
error codes, and the same rule for idempotency keys. It also has three switches
for the faults we must survive:

    fail_next_reads              the next N reads answer 500
    lose_next_write_responses    the next N writes happen, but the answer is lost
    rate_limit_on                more than 30 calls in a minute answer 429
"""

import json
import math
import threading
from datetime import date, timedelta

import httpx2

from app import clock

GOOD_KEY = "good-key"
SERVICEABLE_PINCODES = {"110016", "226010", "400021", "411021", "500032", "560038", "600020", "641012", "800012"}
SLOTS = {"morning", "afternoon", "evening"}
CALLS_PER_MINUTE = 30
PAGE_SIZE_CAP = 50


def error(status: int, code: str, headers: dict | None = None) -> httpx2.Response:
    return httpx2.Response(status, json={"error": {"code": code, "message": code}}, headers=headers)


class FakeTms:
    def __init__(self):
        self.ndrs = {}  # AWB -> failed-delivery record
        self.shipments = {}  # AWB -> shipment
        self.answers_by_key = {}  # idempotency key -> the first answer given for it
        self.write_keys = []  # the key of every write request received, repeats included
        self.calls = []  # (method, path) of every request received
        self.pages_read = []  # the page number of every read of the list of failed deliveries
        self.clients = []  # every TMS client the app made during the test

        self.fail_next_reads = 0
        self.lose_next_write_responses = 0
        self.lost_response_is_a_500 = False  # otherwise the connection just times out
        self.rate_limit_on = False

        self._window_started = None
        self._calls_in_window = 0
        self._lock = threading.Lock()
        self.add_ndr("AWB1")

    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self.handle)

    # Helpers for tests

    def add_ndr(
        self,
        awb: str,
        name: str = "Asha",
        reason_code: str = "CUSTOMER_NOT_REACHABLE",
        language: str = "en",
        brand: str = "Wakefit",
    ) -> dict:
        address = {"line1": "12 Lake Road", "city": "Mumbai", "pincode": "400021"}
        self.ndrs[awb] = {
            "ndr_id": f"NDR-{awb}",
            "awb": awb,
            "brand": brand,
            "reason_code": reason_code,
            "attempt_no": 1,
            "payment_mode": "COD",
            "cod_amount": 1499,
            "customer": {"name": name, "phone": "9000000000", "preferred_language": language},
            "address": dict(address),
            "items": [{"sku": "SKU1", "name": "Kurta", "qty": 1}],
            "status": "open",
        }
        self.shipments[awb] = {
            "awb": awb,
            "brand": brand,
            "status": "NDR",
            "payment_mode": "COD",
            "cod_amount": 1499,
            "address": dict(address),
            "next_attempt": None,
            "opted_out": False,
            "timeline": [{"event": "DELIVERY_FAILED", "detail": reason_code}],
        }
        return self.ndrs[awb]

    def events(self, awb: str, name: str) -> int:
        """How many times an event appears in a shipment's timeline."""
        return sum(1 for entry in self.shipments[awb]["timeline"] if entry["event"] == name)

    def use_up_this_minute(self, seconds_ago: float = 0) -> None:
        """As if someone else on the same key had made all 30 calls, starting that long ago."""
        self._window_started = clock.now() - seconds_ago
        self._calls_in_window = CALLS_PER_MINUTE

    # The API

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        # One request at a time, so tests that call from several threads get honest answers.
        with self._lock:
            return self._handle(request)

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.calls.append((request.method, request.url.path))
        if request.headers.get("authorization") != f"Bearer {GOOD_KEY}":
            return error(401, "UNAUTHORIZED")
        if self.rate_limit_on:
            seconds_left = self._seconds_until_allowed()
            if seconds_left > 0:
                return error(429, "RATE_LIMITED", {"retry-after": str(math.ceil(seconds_left))})

        parts = request.url.path.strip("/").split("/")
        if request.method == "GET":
            if self.fail_next_reads > 0:
                self.fail_next_reads -= 1
                return error(500, "INTERNAL")
            return self._read(parts, request.url.params)
        if request.method == "POST":
            return self._write(parts, request)
        return error(404, "NOT_FOUND")

    def _seconds_until_allowed(self) -> float:
        """Count this call. More than 30 in one minute must wait for the minute to end."""
        now = clock.now()
        if self._window_started is None or now >= self._window_started + 60:
            self._window_started = now
            self._calls_in_window = 0
        self._calls_in_window += 1
        if self._calls_in_window <= CALLS_PER_MINUTE:
            return 0
        return self._window_started + 60 - now

    def _read(self, parts: list[str], params) -> httpx2.Response:
        if parts == ["v1", "ndr"] and params.get("awb"):  # an empty AWB is no filter: the real TMS then lists everything
            found = [self.ndrs[params["awb"]]] if params["awb"] in self.ndrs else []
            return httpx2.Response(200, json={"data": found, "total": len(found), "next_page": None})

        if parts == ["v1", "ndr"]:
            wanted = params.get("status")
            matching = [ndr for ndr in self.ndrs.values() if wanted in (None, ndr["status"])]
            page = int(params.get("page", 1))
            self.pages_read.append(page)
            per_page = min(int(params.get("per_page", PAGE_SIZE_CAP)), PAGE_SIZE_CAP)
            start = (page - 1) * per_page
            more = start + per_page < len(matching)
            body = {
                "data": matching[start : start + per_page],
                "page": page,
                "per_page": per_page,
                "total": len(matching),
                "next_page": page + 1 if more else None,
            }
            return httpx2.Response(200, json=body)

        if parts[:2] == ["v1", "shipments"] and len(parts) == 3:
            if parts[2] not in self.shipments:
                return error(404, "NOT_FOUND")
            return httpx2.Response(200, json=self.shipments[parts[2]])

        if parts[:2] == ["v1", "pincodes"] and len(parts) == 3:
            pincode = parts[2]
            if not pincode.isdigit():
                return error(404, "NOT_FOUND")
            body = {
                "pincode": pincode,
                "valid": len(pincode) == 6,
                "serviceable": pincode in SERVICEABLE_PINCODES,
            }
            return httpx2.Response(200, json=body)

        return error(404, "NOT_FOUND")

    def _write(self, parts: list[str], request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content or b"{}")

        if parts == ["v1", "sandbox", "ndr"]:
            awb = f"AWB{len(self.ndrs) + 1}"
            reason_code = body.get("reason_code", "CUSTOMER_NOT_REACHABLE")
            ndr = self.add_ndr(awb, body.get("customer_name", "Asha"), reason_code, body.get("language", "en"))
            return httpx2.Response(201, json=ndr)

        if parts[:2] != ["v1", "shipments"] or len(parts) != 4 or parts[2] not in self.shipments:
            return error(404, "NOT_FOUND")
        awb, action = parts[2], parts[3]

        key = request.headers.get("idempotency-key")
        self.write_keys.append(key)
        if key is not None and key in self.answers_by_key:
            # Seen before: change nothing, give the first answer again, even if the body differs.
            answer = httpx2.Response(200, json=self.answers_by_key[key], headers={"idempotent-replay": "true"})
        else:
            refusal = self._apply(awb, action, body)
            if refusal is not None:
                return refusal
            if key is not None:
                self.answers_by_key[key] = dict(self.shipments[awb])
            answer = httpx2.Response(200, json=self.shipments[awb])

        if self.lose_next_write_responses > 0:
            # The write has happened, but the caller never gets a usable answer.
            self.lose_next_write_responses -= 1
            if self.lost_response_is_a_500:
                return error(500, "INTERNAL")
            raise httpx2.ReadTimeout("response lost", request=request)
        return answer

    def _apply(self, awb: str, action: str, body: dict) -> httpx2.Response | None:
        """Make the change, or return the 4xx that refuses it."""
        shipment = self.shipments[awb]
        if shipment["opted_out"] and action != "opt-out":
            # After an opt-out the real TMS refuses every other change.
            return error(409, "OPTED_OUT")

        if action == "reattempt":
            today = clock.ist_now().date()
            allowed_dates = {(today + timedelta(days=offset)).isoformat() for offset in range(4)}
            if body.get("date") not in allowed_dates:
                return error(422, "BAD_DATE")
            if date.fromisoformat(body["date"]).weekday() == 6:
                # "Not Sunday" is from the brief. It has not been seen on the real TMS yet.
                return error(422, "BAD_DATE")
            if body.get("slot") not in SLOTS:
                return error(422, "BAD_SLOT")
            shipment["status"] = "REATTEMPT_SCHEDULED"
            shipment["next_attempt"] = {"date": body["date"], "slot": body["slot"]}
            self.ndrs[awb]["status"] = "closed"
            event = "REATTEMPT_SCHEDULED"

        elif action == "address":
            pincode = str(body.get("pincode", ""))
            if not (pincode.isdigit() and len(pincode) == 6):
                return error(422, "BAD_PINCODE")
            if pincode not in SERVICEABLE_PINCODES:
                return error(422, "NOT_SERVICEABLE")
            shipment["address"] = {**shipment["address"], **body}
            event = "ADDRESS_UPDATED"

        elif action == "payment-mode":
            if body.get("mode") != "prepaid":
                return error(422, "BAD_MODE")
            shipment["payment_mode"] = "PREPAID_PENDING"
            event = "PAYMENT_LINK_SENT"

        elif action == "rto":
            shipment["status"] = "RTO_CONFIRMED"
            event = "RTO_CONFIRMED"

        elif action == "opt-out":
            shipment["opted_out"] = True
            event = "CUSTOMER_OPTED_OUT"

        else:
            return error(404, "NOT_FOUND")

        shipment["timeline"].append({"event": event, "detail": json.dumps(body)})
        return None
