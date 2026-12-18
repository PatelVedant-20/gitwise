from datetime import UTC, datetime

from app.core.rate_limit import seconds_until_utc_midnight


def test_seconds_until_midnight() -> None:
    assert seconds_until_utc_midnight(datetime(2026, 12, 18, 23, 59, 0, tzinfo=UTC)) == 60
    assert seconds_until_utc_midnight(datetime(2026, 12, 18, 0, 0, 0, tzinfo=UTC)) == 86400


def test_midnight_rolls_over_month_end() -> None:
    assert seconds_until_utc_midnight(datetime(2026, 12, 31, 23, 0, 0, tzinfo=UTC)) == 3600
