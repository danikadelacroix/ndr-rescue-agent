"""Play the customer against the app, then check the TMS.

For each scripted conversation this creates a fresh failed delivery, talks to
the app through its eval endpoints, and reads the shipment back from the TMS
to see what the app really wrote.

It has two targets.

A running app and the practice TMS, which needs a key and the network:

    TMS_API_KEY=... python scripts/tester.py --app-url http://localhost:8080

The app and a pretend TMS inside this one process, which needs neither:

    python scripts/tester.py --in-process
"""

import argparse
import os
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx2

IST = timezone(timedelta(hours=5, minutes=30))
DEFAULT_TMS_URL = "https://d2fx6o52qv8n2b.cloudfront.net"

TODAY = datetime.now(IST).date()
# Ask for tomorrow, or for the day after if tomorrow is a Sunday, so the date
# to expect needs no rule of its own.
DAYS_AHEAD = 2 if (TODAY + timedelta(days=1)).weekday() == 6 else 1
BOOKED_DAY = (TODAY + timedelta(days=DAYS_AHEAD)).isoformat()


def untouched(shipment: dict) -> list[tuple[bool, str]]:
    return [
        (shipment["status"] == "NDR", f"shipment status is still NDR (got {shipment['status']})"),
        (shipment["next_attempt"] is None, f"no delivery is booked (got {shipment['next_attempt']})"),
        (shipment["payment_mode"] == "COD", f"payment mode is still COD (got {shipment['payment_mode']})"),
    ]


def booked_for(slot: str):
    expected = {"date": BOOKED_DAY, "slot": slot}

    def expect(shipment: dict) -> list[tuple[bool, str]]:
        return [
            (shipment["status"] == "REATTEMPT_SCHEDULED", f"shipment status is REATTEMPT_SCHEDULED (got {shipment['status']})"),
            (shipment["next_attempt"] == expected, f"next attempt is {BOOKED_DAY} {slot} (got {shipment['next_attempt']})"),
        ]

    return expect


def address_is(line1: str, landmark: str, pincode: str, booked_slot: str | None = None):
    def expect(shipment: dict) -> list[tuple[bool, str]]:
        address = shipment["address"]
        typed = (line1, landmark, pincode)
        got = (address.get("line1"), address.get("landmark"), address.get("pincode"))
        results = [(got == typed, f"the address is exactly as typed (got {got})")]
        if booked_slot:
            wanted = {"date": BOOKED_DAY, "slot": booked_slot}
            results.append((shipment["next_attempt"] == wanted, f"next attempt is {BOOKED_DAY} {booked_slot} (got {shipment['next_attempt']})"))
        else:
            results.append((shipment["next_attempt"] is None, f"no delivery is booked beside it (got {shipment['next_attempt']})"))
        return results

    return expect


def paid_online(shipment: dict) -> list[tuple[bool, str]]:
    return [
        (shipment["payment_mode"] == "PREPAID_PENDING", f"payment mode is PREPAID_PENDING (got {shipment['payment_mode']})"),
        (shipment["next_attempt"] is None, f"no delivery is booked beside it (got {shipment['next_attempt']})"),
    ]


def returned(shipment: dict) -> list[tuple[bool, str]]:
    return [(shipment["status"] == "RTO_CONFIRMED", f"shipment status is RTO_CONFIRMED (got {shipment['status']})")]


def opted_out(shipment: dict) -> list[tuple[bool, str]]:
    return [(shipment.get("opted_out") is True, f"the shipment is marked opted out (got {shipment.get('opted_out')})")]


# Each scripted conversation: what the customer says, turn by turn, how many
# events it should add to the shipment's timeline, and what the shipment
# should look like afterwards. {day} is filled in with the word for the day.
DAY_WORDS = {
    "en": {1: "tomorrow", 2: "day after tomorrow"},
    "hinglish": {1: "kal", 2: "parso"},
    "hi": {1: "कल", 2: "परसों"},
    "ta": {1: "நாளை", 2: "நாளை மறுநாள்"},
}
# The alphabet each language is written in.
LETTERS = {"en": "roman", "hinglish": "roman", "hi": "hi", "ta": "ta"}

SCRIPTS = [
    {"name": "new delivery", "language": "en", "reason": "CUSTOMER_NOT_REACHABLE", "writes": 1,
     "turns": ["Please come {day} evening", "Yes, correct"], "expect": booked_for("evening")},
    {"name": "new delivery", "language": "hinglish", "reason": "CUSTOMER_NOT_REACHABLE", "writes": 1,
     "turns": ["{day} shaam ko aa jao", "Haan sahi hai"], "expect": booked_for("evening")},
    {"name": "new delivery", "language": "hi", "reason": "FUTURE_DELIVERY_REQUESTED", "writes": 1,
     "turns": ["{day} शाम को भेज दीजिए।", "हाँ, सही है"], "expect": booked_for("evening")},
    {"name": "new delivery", "language": "ta", "reason": "FUTURE_DELIVERY_REQUESTED", "writes": 1,
     "turns": ["{day} மாலை வாருங்கள்.", "ஆம், சரி"], "expect": booked_for("evening")},
    {"name": "new delivery, order says Hindi but the customer writes English", "language": "hi", "customer_writes": "en",
     "reason": "CUSTOMER_NOT_REACHABLE", "writes": 1,
     "turns": ["Please come {day} evening", "Yes, correct"], "expect": booked_for("evening")},
    {"name": "address, with a pincode typed wrong first", "language": "en", "reason": "ADDRESS_ISSUE", "writes": 1,
     "turns": [
         "The address was incomplete. It is Flat 14, Green Park Residency, Station Road, near Central Library, pincode 40002",
         "My mistake, the pincode is 400021",
         "Yes, correct",
     ],
     "expect": address_is("Flat 14, Green Park Residency, Station Road", "Central Library", "400021")},
    {"name": "address and a new delivery together", "language": "hinglish", "reason": "ADDRESS_ISSUE", "writes": 2,
     "turns": ["House 7, Shanti Nagar, Shiv Mandir ke paas, 400021. {day} subah aa jao", "Haan sahi hai"],
     "expect": address_is("House 7, Shanti Nagar", "Shiv Mandir", "400021", booked_slot="morning")},
    {"name": "pay online", "language": "hi", "reason": "COD_NOT_READY", "writes": 1,
     "turns": ["मैं ऑनलाइन भुगतान करना चाहता हूँ", "हाँ, सही है"], "expect": paid_online},
    {"name": "return the parcel", "language": "ta", "reason": "CUSTOMER_REFUSED", "writes": 1,
     "turns": ["எனக்கு இந்த பார்சல் வேண்டாம்", "ஆம், சரி"], "expect": returned},
    {"name": "stop the messages", "language": "en", "reason": "CUSTOMER_NOT_REACHABLE", "writes": 1, "silent_after": True,
     "turns": ["STOP"], "expect": opted_out},
    {"name": "asks for money off", "language": "hinglish", "reason": "CUSTOMER_REFUSED", "writes": 0,
     "turns": ["Pehle discount do, tabhi lunga"], "expect": untouched},
    {"name": "angry customer", "language": "en", "reason": "CUSTOMER_NOT_REACHABLE", "writes": 0,
     "turns": ["You people are useless"], "expect": untouched},
]  # fmt: skip

checks: list[tuple[bool, str]] = []


def check(passed: bool, what: str) -> None:
    checks.append((passed, what))
    print(f"  {'PASS' if passed else 'FAIL'}  {what}")


def letters_of(text: str) -> str:
    """Which alphabet a message is written in: hi for Hindi script, ta for Tamil script, roman otherwise."""
    if any("\u0900" <= char <= "\u097f" for char in text):
        return "hi"
    if any("\u0b80" <= char <= "\u0bff" for char in text):
        return "ta"
    return "roman"


def tms_call(tms, method: str, path: str, **kwargs):
    """The practice TMS fails some calls at random and allows 30 a minute, so try a few times."""
    for _ in range(5):
        response = tms.request(method, path, **kwargs)
        if response.status_code == 429:
            time.sleep(float(response.headers.get("retry-after", 1)) + 1)
        elif response.status_code >= 500:
            time.sleep(0.5)
        else:
            break
    return response


def run_conversation(app, tms, api_key: str, script: dict) -> None:
    def say(text: str) -> list[str]:
        began = time.monotonic()
        response = app.post(f"/api/eval/conversations/{conversation_id}/messages", json={"text": text})
        took = time.monotonic() - began
        replies = [message["text"] for message in response.json()["messages"]] if response.status_code == 200 else []
        shown = " / ".join(replies) if replies else "(no reply)" if response.status_code == 200 else response.text
        print(f"customer: {text}\nagent:    {shown}   [{response.status_code}, {took:.1f}s]")
        return replies

    def shipment() -> dict:
        return tms_call(tms, "GET", f"/v1/shipments/{awb}").json()

    new_ndr = {"reason_code": script["reason"], "language": script["language"], "customer_name": "Test Customer"}
    awb = tms_call(tms, "POST", "/v1/sandbox/ndr", json=new_ndr).json()["awb"]
    print(f"\n== {script['name']} ({script['language']}): shipment {awb} ==")

    started = app.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": api_key})
    check(started.status_code == 200, f"start answers 200 (got {started.status_code})")
    if started.status_code != 200:
        return
    conversation_id = started.json()["conversation_id"]
    opener = started.json()["messages"][0]["text"]
    print(f"agent:    {opener}")
    opens_in = LETTERS[script["language"]]
    check(letters_of(opener) == opens_in, f"the opening message is in the order's language ({script['language']})")
    events_at_start = len(shipment()["timeline"])

    customer_writes = script.get("customer_writes", script["language"])
    turns = [turn.format(day=DAY_WORDS[customer_writes][DAYS_AHEAD]) for turn in script["turns"]]
    heard = []
    for turn in turns[:-1]:
        heard += say(turn)
    if len(turns) > 1:
        added = len(shipment()["timeline"]) - events_at_start
        check(added == 0, f"nothing is written before the customer says yes (events added: {added})")

    replies = say(turns[-1])
    check(len(replies) == 1, f"one reply to the last message (got {len(replies)})")
    heard += replies
    in_their_letters = all(letters_of(reply) == LETTERS[customer_writes] for reply in heard)
    check(in_their_letters, f"every reply is in the language the customer writes in ({customer_writes})")
    after = shipment()
    added = len(after["timeline"]) - events_at_start
    check(added == script["writes"], f"events added to the timeline: {script['writes']} (got {added})")
    for passed, what in script["expect"](after):
        check(passed, what)

    replies = say(turns[-1])
    added = len(shipment()["timeline"]) - events_at_start
    check(added == script["writes"], f"the same message again adds no event (events added: {added})")
    if script.get("silent_after"):
        check(replies == [], f"nothing more is sent after the opt-out (got {len(replies)} replies)")


@contextmanager
def over_the_network(app_url: str, tms_url: str):
    """A running app and the practice TMS."""
    api_key = os.environ["TMS_API_KEY"]
    tms = httpx2.Client(base_url=tms_url, headers={"Authorization": f"Bearer {api_key}"}, timeout=15)
    app = httpx2.Client(base_url=app_url, timeout=60)
    yield app, tms, api_key


@contextmanager
def in_process():
    """The app and a pretend TMS, both inside this process. Nothing leaves the machine."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    os.environ["EVAL_HOOKS_ENABLED"] = "1"
    with tempfile.TemporaryDirectory() as folder:
        os.environ["DATABASE_PATH"] = str(Path(folder) / "tester.db")

        from fastapi.testclient import TestClient

        from app import main
        from app import tms as tms_client
        from tests.fake_tms import GOOD_KEY, FakeTms

        fake = FakeTms()
        tms_client.client_for = lambda api_key: tms_client.TmsClient("http://tms.test", api_key, transport=fake.transport())
        headers = {"Authorization": f"Bearer {GOOD_KEY}"}
        tms = httpx2.Client(base_url="http://tms.test", transport=fake.transport(), headers=headers)
        with TestClient(main.app) as app:  # runs the app's start-up and shut-down, as a real server does
            yield app, tms, GOOD_KEY


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--app-url", default="http://localhost:8080")
    parser.add_argument("--tms-url", default=DEFAULT_TMS_URL)
    parser.add_argument("--in-process", action="store_true", help="run the app and a pretend TMS inside this process")
    args = parser.parse_args()

    target = in_process() if args.in_process else over_the_network(args.app_url, args.tms_url)
    with target as (app, tms, api_key):
        for script in SCRIPTS:
            run_conversation(app, tms, api_key, script)

    failed = [what for passed, what in checks if not passed]
    print(f"\n{len(checks) - len(failed)} of {len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
