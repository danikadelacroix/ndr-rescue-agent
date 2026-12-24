import logging
import random

import httpx2
import pytest

from app import budget, config
from app.tms import MAX_ATTEMPTS, TmsClient, TmsRejected, TmsUnavailable, field
from tests.fake_tms import GOOD_KEY
from tests.times import TOMORROW


@pytest.fixture
def client(fake_tms):
    return TmsClient("http://tms.test", GOOD_KEY, transport=fake_tms.transport())


def tomorrow_evening():
    return {"date": TOMORROW, "slot": "evening"}


# Reads


def test_find_ndr_returns_the_record(client):
    assert client.find_ndr("AWB1")["ndr_id"] == "NDR-AWB1"


def test_find_ndr_returns_none_for_an_unknown_shipment(client):
    assert client.find_ndr("NO-SUCH-AWB") is None


def test_a_failed_read_is_sent_again(client, fake_tms):
    fake_tms.fail_next_reads = 3

    assert client.find_ndr("AWB1") is not None
    assert len(fake_tms.calls) == 4


def test_it_gives_up_after_the_allowed_number_of_tries(client, fake_tms):
    fake_tms.fail_next_reads = 100

    with pytest.raises(TmsUnavailable):
        client.find_ndr("AWB1")
    assert len(fake_tms.calls) == MAX_ATTEMPTS


def test_a_wrong_key_is_refused_and_not_sent_again(fake_tms):
    client = TmsClient("http://tms.test", "wrong-key", transport=fake_tms.transport())

    with pytest.raises(TmsRejected) as refusal:
        client.find_ndr("AWB1")
    assert refusal.value.status == 401
    assert len(fake_tms.calls) == 1


def test_ndr_list_comes_in_pages(client, fake_tms):
    for number in range(2, 61):  # AWB1 already exists, so 60 in all
        fake_tms.add_ndr(f"AWB{number}")

    first = client.list_ndrs(page=1)
    second = client.list_ndrs(page=2)

    assert len(first["data"]) == 50 and first["next_page"] == 2
    assert len(second["data"]) == 10 and second["next_page"] is None


@pytest.mark.parametrize(
    "pincode, valid, serviceable",
    [
        ("400021", True, True),
        ("110001", True, False),  # a real pincode the courier does not deliver to
        ("40002", False, False),  # five digits
        ("abc", False, False),  # the TMS answers 404 for this
    ],
)
def test_check_pincode(client, pincode, valid, serviceable):
    answer = client.check_pincode(pincode)

    assert (answer["valid"], answer["serviceable"]) == (valid, serviceable)


# Writes


def test_a_write_changes_the_shipment(client, fake_tms):
    client.write("AWB1", "reattempt", tomorrow_evening(), "key-1")

    assert fake_tms.shipments["AWB1"]["next_attempt"] == tomorrow_evening()
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1


def test_a_refused_write_is_not_sent_again(client, fake_tms):
    with pytest.raises(TmsRejected) as refusal:
        client.write("AWB1", "reattempt", {"date": tomorrow_evening()["date"], "slot": "midnight"}, "key-1")

    assert refusal.value.code == "BAD_SLOT"
    assert len(fake_tms.write_keys) == 1


def test_after_an_opt_out_every_other_write_is_refused(client, fake_tms):
    client.write("AWB1", "opt-out", {}, "key-1")

    for action, payload in [("reattempt", tomorrow_evening()), ("rto", {}), ("payment-mode", {"mode": "prepaid"})]:
        with pytest.raises(TmsRejected) as refusal:
            client.write("AWB1", action, payload, f"key-{action}")
        assert (refusal.value.status, refusal.value.code) == (409, "OPTED_OUT")


@pytest.mark.parametrize("lost_response_is_a_500", [False, True])
def test_a_lost_answer_is_resent_with_the_same_key_and_acts_once(client, fake_tms, lost_response_is_a_500):
    fake_tms.lose_next_write_responses = 2
    fake_tms.lost_response_is_a_500 = lost_response_is_a_500

    client.write("AWB1", "reattempt", tomorrow_evening(), "key-1")

    assert fake_tms.write_keys == ["key-1", "key-1", "key-1"]
    assert fake_tms.events("AWB1", "REATTEMPT_SCHEDULED") == 1


def test_500_writes_with_faults_leave_exactly_500_events(client, fake_tms, fake_clock):
    dice = random.Random(22)
    fake_tms.rate_limit_on = True

    for number in range(500):
        fake_clock.time += 5  # one confirmed booking every five seconds
        fake_tms.lose_next_write_responses = dice.choice([0, 0, 0, 1, 2])
        fake_tms.lost_response_is_a_500 = dice.choice([True, False])
        client.write("AWB1", "rto", {"reason": f"write {number}"}, f"key-{number}")

    assert fake_tms.events("AWB1", "RTO_CONFIRMED") == 500
    assert len(set(fake_tms.write_keys)) == 500
    assert len(fake_tms.write_keys) > 500  # some really were sent more than once


# Rate limit


def test_a_429_is_waited_out_and_the_call_goes_through(client, fake_tms, fake_clock):
    fake_tms.rate_limit_on = True
    fake_tms.use_up_this_minute(seconds_ago=29)  # so the TMS says: wait 31 seconds

    assert client.find_ndr("AWB1") is not None
    assert sum(fake_clock.sleeps) >= 31


def test_a_429_longer_than_the_time_budget_gives_up_without_waiting(client, fake_tms, fake_clock, monkeypatch):
    monkeypatch.setattr(config, "TMS_CALL_BUDGET_SECONDS", 10)
    fake_tms.rate_limit_on = True
    fake_tms.use_up_this_minute()

    with pytest.raises(TmsUnavailable):
        client.find_ndr("AWB1")
    assert sum(fake_clock.sleeps) < 10


def test_our_own_limiter_keeps_us_under_the_tms_limit(client, fake_tms, fake_clock):
    fake_tms.rate_limit_on = True
    began = fake_clock.now()

    for _ in range(100):
        fake_clock.time += 1  # asked for once a second, which is 60 a minute
        client.find_ndr("AWB1")

    assert len(fake_tms.calls) == 100  # no 429s, so nothing had to be sent twice
    assert fake_clock.now() - began > 180  # held to 25 a minute, so 100 calls take over three minutes


def test_a_burst_too_big_for_the_time_budget_fails_fast(client, fake_clock):
    for _ in range(25):
        client.find_ndr("AWB1")

    # The 26th call in the same instant would have to wait a full minute.
    with pytest.raises(TmsUnavailable):
        client.find_ndr("AWB1")
    assert fake_clock.sleeps == []


# One budget for the whole request


def test_inside_a_request_the_requests_budget_wins_when_it_is_shorter(client, fake_tms, fake_clock, monkeypatch):
    monkeypatch.setattr(config, "REQUEST_BUDGET_SECONDS", 20)
    fake_tms.rate_limit_on = True
    fake_tms.use_up_this_minute(seconds_ago=29)  # wait 31 seconds: fine for one call's 45, too long for this request

    with budget.for_request():
        with pytest.raises(TmsUnavailable):
            client.find_ndr("AWB1")
    assert sum(fake_clock.sleeps) < 20


def test_time_the_request_has_already_spent_is_not_given_back(client, fake_tms, fake_clock, monkeypatch):
    monkeypatch.setattr(config, "REQUEST_BUDGET_SECONDS", 50)
    fake_tms.rate_limit_on = True

    with budget.for_request():
        fake_clock.sleep(30)  # say, a slow model and a wait for the chat's turn
        fake_tms.use_up_this_minute(seconds_ago=29)  # the TMS says: wait 31 seconds, and 20 are left
        with pytest.raises(TmsUnavailable):
            client.find_ndr("AWB1")
    assert sum(fake_clock.sleeps) == 30  # no waiting was started that could not have finished


def test_two_calls_in_one_request_share_its_budget(client, fake_tms, fake_clock, monkeypatch):
    monkeypatch.setattr(config, "REQUEST_BUDGET_SECONDS", 50)
    fake_tms.rate_limit_on = True

    with budget.for_request():
        fake_tms.use_up_this_minute(seconds_ago=29)
        assert client.find_ndr("AWB1") is not None  # sat out 31 seconds
        fake_tms.use_up_this_minute(seconds_ago=29)
        with pytest.raises(TmsUnavailable):
            client.find_ndr("AWB1")  # another 31 would pass the 50
    assert 31 <= sum(fake_clock.sleeps) < 50


def test_a_call_outside_any_request_still_has_its_own_limit(client, fake_tms, fake_clock, monkeypatch):
    monkeypatch.setattr(config, "TMS_CALL_BUDGET_SECONDS", 10)
    monkeypatch.setattr(config, "REQUEST_BUDGET_SECONDS", 1000)
    fake_tms.rate_limit_on = True
    fake_tms.use_up_this_minute()

    with budget.for_request():
        with pytest.raises(TmsUnavailable):
            client.find_ndr("AWB1")
    assert sum(fake_clock.sleeps) < 10


def waits_seen_by(fake_tms):
    """A client whose every request notes how long it was allowed to wait on the TMS."""
    seen = []

    def handle(request):
        seen.append(request.extensions["timeout"])
        return fake_tms.handle(request)

    return TmsClient("http://tms.test", GOOD_KEY, transport=httpx2.MockTransport(handle)), seen


def test_one_try_normally_waits_three_seconds_to_connect_and_eight_for_the_answer(fake_tms):
    client, seen = waits_seen_by(fake_tms)

    client.find_ndr("AWB1")

    assert (seen[0]["connect"], seen[0]["read"]) == (3.0, 8.0)


def test_no_try_waits_on_the_tms_for_longer_than_the_request_has_left(fake_tms, fake_clock, monkeypatch):
    monkeypatch.setattr(config, "REQUEST_BUDGET_SECONDS", 50)
    client, seen = waits_seen_by(fake_tms)

    with budget.for_request():
        fake_clock.sleep(48)
        client.find_ndr("AWB1")

    assert (seen[0]["connect"], seen[0]["read"]) == (2.0, 2.0)


# The record must be the one asked for


@pytest.mark.parametrize("awb", ["", "   "])
def test_an_empty_awb_finds_nothing_and_the_tms_is_not_asked(client, fake_tms, awb):
    assert client.find_ndr(awb) is None
    assert fake_tms.calls == []


def test_the_pretend_tms_lists_everything_for_an_empty_awb_as_the_real_one_does(fake_tms):
    answer = httpx2.Client(transport=fake_tms.transport(), headers={"Authorization": f"Bearer {GOOD_KEY}"}).get(
        "http://tms.test/v1/ndr", params={"awb": ""}
    )

    assert [record["awb"] for record in answer.json()["data"]] == ["AWB1"]


@pytest.mark.parametrize("records", [[{"awb": "AWB2", "ndr_id": "NDR-2"}], [{"ndr_id": "NDR-1"}], [{"awb": "awb1"}], [{"awb": "AWB1 extra"}]])
def test_a_record_for_some_other_shipment_is_not_taken(records):
    assert answering({"data": records}).find_ndr("AWB1") is None


def test_the_record_for_the_awb_asked_for_is_picked_out_of_several():
    records = [{"awb": "AWB2", "ndr_id": "NDR-2"}, 7, {"awb": "AWB1", "ndr_id": "NDR-1"}]

    assert answering({"data": records}).find_ndr("AWB1")["ndr_id"] == "NDR-1"


# Answers in a shape we do not know


def answering(body):
    return TmsClient("http://tms.test", GOOD_KEY, transport=httpx2.MockTransport(lambda request: httpx2.Response(200, json=body)))


@pytest.mark.parametrize("body", [["a", "list"], "text", 5, None])
def test_an_answer_that_is_not_a_json_object_is_no_clear_answer(body):
    with pytest.raises(TmsUnavailable):
        answering(body).find_ndr("AWB1")


@pytest.mark.parametrize("body", [{}, {"data": None}, {"data": "text"}, {"data": []}, {"data": [7]}, {"data": {"a": 1}}])
def test_find_ndr_finds_nothing_in_an_answer_without_a_list_of_records(body):
    assert answering(body).find_ndr("AWB1") is None


@pytest.mark.parametrize(
    "path, found",
    [
        (("ndr_id",), "NDR-1"),
        (("customer", "name"), "Asha"),
        (("items", 0, "name"), "Kurta"),
        (("number",), "4711"),  # an id that came as a number is read as text
        (("padded",), "text"),
        (("missing",), None),
        (("customer", "missing"), None),
        (("items", 3, "name"), None),
        (("empty",), None),
        (("blank",), None),
        (("customer",), None),  # a record is not a piece of text
        (("items",), None),
        (("yes",), None),
        (("price",), None),
        (("brand", "name"), None),  # asking for a part of something that has no parts
        (("items", "first"), None),
    ],
)
def test_field_reads_one_piece_of_text_from_a_record_and_never_fails(path, found):
    record = {
        "ndr_id": "NDR-1",
        "customer": {"name": "Asha"},
        "items": [{"name": "Kurta"}],
        "number": 4711,
        "padded": "  text ",
        "empty": None,
        "blank": "   ",
        "yes": True,
        "price": 14.5,
        "brand": "Wakefit",
    }

    assert field(record, *path) == found


@pytest.mark.parametrize("record", [None, "text", 5, [], [1, 2]])
def test_field_of_something_that_is_not_a_record_is_nothing(record):
    assert field(record, "name") is None


# The key stays out of sight


def test_the_key_never_reaches_logs_or_error_messages(client, fake_tms, caplog):
    caplog.set_level(logging.DEBUG)
    fake_tms.fail_next_reads = 100

    with pytest.raises(TmsUnavailable) as failure:
        client.find_ndr("AWB1")
    with pytest.raises(TmsRejected) as refusal:
        client.write("AWB1", "reattempt", {"date": "never", "slot": "evening"}, "key-1")

    assert GOOD_KEY not in caplog.text
    assert GOOD_KEY not in str(failure.value) + str(refusal.value) + repr(client)
