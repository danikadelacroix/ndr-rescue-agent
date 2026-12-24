import io
import logging
import os

# Switch the eval endpoints on before any test imports the app.
os.environ["EVAL_HOOKS_ENABLED"] = "1"

import pytest

from app import clock, config, conversation, db, limiter, main, model, outbox, pincodes, poller, tms
from tests.fake_model import FakeModel
from tests.fake_tms import FakeTms
from tests.times import START


class FakeClock:
    """A pretend clock. Sleeping moves it forward at once, so no test really waits.

    The date and time stay at a Wednesday morning until a test sets `ist`.
    """

    def __init__(self):
        self.time = 1000.0
        self.sleeps = []
        self.ist = START

    def now(self) -> float:
        return self.time

    def ist_now(self):
        return self.ist

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.time += seconds


@pytest.fixture(autouse=True)
def fake_clock(monkeypatch):
    """Every test runs on the pretend clock and starts with no rate-limit history."""
    pretend = FakeClock()
    monkeypatch.setattr(clock, "now", pretend.now)
    monkeypatch.setattr(clock, "sleep", pretend.sleep)
    monkeypatch.setattr(clock, "ist_now", pretend.ist_now)
    limiter._limiters.clear()
    return pretend


@pytest.fixture(autouse=True)
def empty_database(monkeypatch, tmp_path):
    """Every test gets its own new, empty database file."""
    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(config, "TMS_BASE_URL", "http://tms.invalid")  # no test may reach a real TMS
    db.create_tables()
    outbox._being_sent.clear()
    conversation._locks.clear()
    pincodes._served.clear()
    # The timer opens no chat by itself unless a test names a pilot brand.
    monkeypatch.setattr(config, "PILOT_BRANDS", [])
    monkeypatch.setattr(poller, "_next_page", 1)


@pytest.fixture
def fake_tms(monkeypatch):
    """A pretend TMS. Every TMS client the app makes during the test talks to it."""
    fake = FakeTms()

    def client_for(api_key):
        client = tms.TmsClient("http://tms.test", api_key, transport=fake.transport())
        fake.clients.append(client)
        return client

    monkeypatch.setattr(tms, "client_for", client_for)
    return fake


@pytest.fixture(autouse=True)
def no_real_model(monkeypatch):
    """The language model is switched off, and no test can reach a real one even by mistake."""

    def refuse(system, user):
        raise AssertionError("a test tried to call the real language model")

    monkeypatch.setattr(config, "MODEL_API_KEY", "")
    monkeypatch.setattr(model, "_send", refuse)


@pytest.fixture
def fake_model(monkeypatch, no_real_model):
    """A pretend language model, switched on. The test sets what it answers and reads what it was sent."""
    fake = FakeModel()
    monkeypatch.setattr(config, "MODEL_API_KEY", "test-key")
    monkeypatch.setattr(model, "_send", fake)
    return fake


@pytest.fixture
def production_logs():
    """Logging set up the way the running app sets it up. Gives the text the app's console was sent."""
    loggers = [logging.getLogger(name) for name in ("app", "httpx2", "httpx", "httpcore", "anthropic")]
    before = [(logger.handlers, logger.level, logger.propagate) for logger in loggers]
    main.set_up_logging()
    console = io.StringIO()
    logging.getLogger("app").handlers[0].setStream(console)
    yield console
    for logger, (handlers, level, propagate) in zip(loggers, before):
        logger.handlers, logger.level, logger.propagate = handlers, level, propagate
