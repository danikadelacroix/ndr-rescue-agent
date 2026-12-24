"""Asking the TMS whether a pincode is delivered to."""

from app import pincodes
from app.tms import MAX_ATTEMPTS, TmsClient
from tests.fake_tms import GOOD_KEY

LOOKUP = ("GET", "/v1/pincodes/500032")


def client(fake_tms):
    return TmsClient("http://tms.test", GOOD_KEY, transport=fake_tms.transport())


def test_a_yes_is_remembered_and_not_asked_for_again(fake_tms):
    assert pincodes.is_served(client(fake_tms), "500032") is True
    assert pincodes.is_served(client(fake_tms), "500032") is True

    assert fake_tms.calls.count(LOOKUP) == 1


def test_a_no_is_asked_again_each_time(fake_tms):
    assert pincodes.is_served(client(fake_tms), "110001") is False
    assert pincodes.is_served(client(fake_tms), "110001") is False

    assert fake_tms.calls.count(("GET", "/v1/pincodes/110001")) == 2


def test_no_answer_from_the_tms_is_not_a_no_and_is_not_remembered(fake_tms):
    fake_tms.fail_next_reads = MAX_ATTEMPTS

    assert pincodes.is_served(client(fake_tms), "500032") is None
    assert pincodes.is_served(client(fake_tms), "500032") is True


def test_a_yes_for_one_tms_account_is_not_a_yes_for_another(fake_tms):
    class OtherAccount:
        tenant = "another-account"

        def check_pincode(self, pincode):
            return {"pincode": pincode, "valid": True, "serviceable": False}

    assert pincodes.is_served(client(fake_tms), "500032") is True
    assert pincodes.is_served(OtherAccount(), "500032") is False


def test_a_pincode_the_tms_calls_not_real_is_not_served_whatever_else_it_says():
    class OddTms:
        tenant = "odd"

        def check_pincode(self, pincode):
            return {"pincode": pincode, "valid": False, "serviceable": True}

    assert pincodes.is_served(OddTms(), "000000") is False


def test_the_memory_is_emptied_when_it_is_full(fake_tms, monkeypatch):
    monkeypatch.setattr(pincodes, "REMEMBER_AT_MOST", 1)

    pincodes.is_served(client(fake_tms), "500032")
    pincodes.is_served(client(fake_tms), "560038")

    assert len(pincodes._served) == 1
