from app.limiter import BACKGROUND_CALLS_PER_MINUTE, CALLS_PER_MINUTE, RateLimiter, limiter_for

FAR_AWAY = float("inf")


def test_calls_under_the_limit_do_not_wait(fake_clock):
    limiter = RateLimiter()

    for _ in range(CALLS_PER_MINUTE):
        assert limiter.wait_for_turn(FAR_AWAY)

    assert fake_clock.sleeps == []


def test_the_call_over_the_limit_waits_for_the_oldest_to_turn_a_minute_old(fake_clock):
    limiter = RateLimiter()
    for _ in range(CALLS_PER_MINUTE):
        limiter.wait_for_turn(FAR_AWAY)
        fake_clock.time += 1  # one call a second, so the oldest is 25 seconds old

    assert limiter.wait_for_turn(FAR_AWAY)

    assert fake_clock.sleeps == [35]


def test_background_work_stops_early_and_leaves_room_for_customers(fake_clock):
    limiter = RateLimiter()
    for _ in range(BACKGROUND_CALLS_PER_MINUTE):
        limiter.wait_for_turn(FAR_AWAY, background=True)

    assert limiter.wait_for_turn(FAR_AWAY)  # a customer call goes straight through
    assert fake_clock.sleeps == []

    assert limiter.wait_for_turn(FAR_AWAY, background=True)  # background has to wait
    assert fake_clock.sleeps == [60]


def test_a_pause_holds_every_call_back(fake_clock):
    limiter = RateLimiter()
    limiter.pause(31)

    assert limiter.wait_for_turn(FAR_AWAY)

    assert fake_clock.sleeps == [31]


def test_it_gives_up_at_once_when_the_wait_is_too_long(fake_clock):
    limiter = RateLimiter()
    limiter.pause(31)

    assert not limiter.wait_for_turn(give_up_at=fake_clock.now() + 10)
    assert fake_clock.sleeps == []

    # The call that gave up was not counted: a full 25 still fit after the pause.
    fake_clock.time += 31
    for _ in range(CALLS_PER_MINUTE):
        assert limiter.wait_for_turn(FAR_AWAY)
    assert fake_clock.sleeps == []


def test_one_limiter_per_tenant():
    assert limiter_for("tenant-a") is limiter_for("tenant-a")
    assert limiter_for("tenant-a") is not limiter_for("tenant-b")


def test_the_table_of_limiters_does_not_hold_the_key():
    from app import limiter
    from app.tms import TmsClient

    TmsClient("http://tms.test", "a-very-secret-key")

    assert len(limiter._limiters) == 1
    assert "a-very-secret-key" not in str(limiter._limiters)
