"""Play the customer against a running app, then check the TMS.

Creates a fresh failed delivery on the practice TMS, runs one conversation
through the app's eval endpoints, and reads the shipment back to see what the
app really wrote.

Usage:
    TMS_API_KEY=... python scripts/tester.py --app-url http://localhost:8080
"""

import argparse
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import httpx2

IST = timezone(timedelta(hours=5, minutes=30))
DEFAULT_TMS_URL = "https://d2fx6o52qv8n2b.cloudfront.net"

checks: list[tuple[bool, str]] = []


def check(passed: bool, what: str) -> None:
    checks.append((passed, what))
    print(f"  {'PASS' if passed else 'FAIL'}  {what}")


def tms_call(tms: httpx2.Client, method: str, path: str, **kwargs) -> httpx2.Response:
    """The practice TMS fails some calls at random, so try a few times."""
    for _ in range(5):
        response = tms.request(method, path, **kwargs)
        if response.status_code < 500:
            break
        time.sleep(0.5)
    return response


def reattempt_events(shipment: dict) -> int:
    return sum(1 for entry in shipment["timeline"] if entry["event"] == "REATTEMPT_SCHEDULED")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--app-url", default="http://localhost:8080")
    parser.add_argument("--tms-url", default=DEFAULT_TMS_URL)
    args = parser.parse_args()

    api_key = os.environ["TMS_API_KEY"]
    tms = httpx2.Client(base_url=args.tms_url, headers={"Authorization": f"Bearer {api_key}"}, timeout=15)
    app = httpx2.Client(base_url=args.app_url, timeout=60)

    def say(conversation_id: str, text: str) -> str:
        began = time.monotonic()
        response = app.post(f"/api/eval/conversations/{conversation_id}/messages", json={"text": text})
        took = time.monotonic() - began
        reply = response.json()["messages"][0]["text"] if response.status_code == 200 else response.text
        print(f"customer: {text}\nagent:    {reply}   [{response.status_code}, {took:.1f}s]")
        return reply

    def shipment(awb: str) -> dict:
        return tms_call(tms, "GET", f"/v1/shipments/{awb}").json()

    ndr = tms_call(
        tms,
        "POST",
        "/v1/sandbox/ndr",
        json={"reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en", "customer_name": "Test Customer"},
    ).json()
    awb = ndr["awb"]
    print(f"created shipment {awb} on the practice TMS\n")

    started = app.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": api_key})
    check(started.status_code == 200, f"start answers 200 (got {started.status_code})")
    if started.status_code != 200:
        return 1
    conversation_id = started.json()["conversation_id"]
    print(f"agent:    {started.json()['messages'][0]['text']}")

    tomorrow = (datetime.now(IST) + timedelta(days=1)).date().isoformat()
    say(conversation_id, "Please come tomorrow evening")
    before = shipment(awb)
    check(before["status"] == "NDR" and before["next_attempt"] is None, "nothing is written before the customer says yes")

    say(conversation_id, "Yes, correct")
    after = shipment(awb)
    check(after["status"] == "REATTEMPT_SCHEDULED", f"shipment status is REATTEMPT_SCHEDULED (got {after['status']})")
    check(
        after["next_attempt"] == {"date": tomorrow, "slot": "evening"},
        f"next attempt is {tomorrow} evening (got {after['next_attempt']})",
    )
    check(reattempt_events(after) == 1, f"exactly one re-attempt event in the timeline (got {reattempt_events(after)})")

    say(conversation_id, "Yes, correct")
    again = shipment(awb)
    check(reattempt_events(again) == 1, f"a repeated yes adds no second event (got {reattempt_events(again)})")

    failed = [what for passed, what in checks if not passed]
    print(f"\n{len(checks) - len(failed)} of {len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
