"""A stand-in for the TMS, used only in tests.

It keeps the one rule that matters for write-backs: a write whose idempotency
key it has seen before changes nothing and gets the first answer again.
"""

import json

import httpx2

GOOD_KEY = "good-key"
NDR = {
    "ndr_id": "NDR1",
    "awb": "AWB1",
    "brand": "Wakefit",
    "reason_code": "CUSTOMER_NOT_REACHABLE",
    "customer": {"name": "Asha", "phone": "9000000000", "preferred_language": "en"},
    "items": [{"sku": "SKU1", "name": "Kurta", "qty": 1}],
    "status": "open",
}


def error(status: int, code: str) -> httpx2.Response:
    return httpx2.Response(status, json={"error": {"code": code, "message": code}})


class FakeTms:
    def __init__(self):
        self.timeline = []  # one entry per write that really happened
        self.write_requests = []  # every write request received, repeats included
        self.answers_by_key = {}
        self.lose_next_write_response = False
        self.fail_next_reads = 0

    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self.handle)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        if request.headers.get("authorization") != f"Bearer {GOOD_KEY}":
            return error(401, "UNAUTHORIZED")

        if request.method == "GET" and request.url.path == "/v1/ndr":
            if self.fail_next_reads > 0:
                self.fail_next_reads -= 1
                return error(500, "INTERNAL")
            found = [NDR] if request.url.params.get("awb") == NDR["awb"] else []
            return httpx2.Response(200, json={"data": found, "total": len(found), "next_page": None})

        if request.method == "POST" and request.url.path == f"/v1/shipments/{NDR['awb']}/reattempt":
            key = request.headers["idempotency-key"]
            body = json.loads(request.content)
            self.write_requests.append((key, body))
            if key not in self.answers_by_key:
                self.timeline.append(body)
                self.answers_by_key[key] = {"status": "REATTEMPT_SCHEDULED", "next_attempt": body}
            if self.lose_next_write_response:
                # The write happened, but the caller never hears back.
                self.lose_next_write_response = False
                raise httpx2.ReadTimeout("response lost", request=request)
            return httpx2.Response(200, json=self.answers_by_key[key])

        return error(404, "NOT_FOUND")
