from datetime import UTC, datetime, timedelta

from app.core.clock import FakeClock, SystemClock


def test_fake_clock_advance() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    clock = FakeClock(start)
    assert clock.now() == start
    clock.advance(timedelta(hours=2))
    assert clock.now() == start + timedelta(hours=2)


def test_system_clock_is_timezone_aware() -> None:
    assert SystemClock().now().tzinfo is not None
