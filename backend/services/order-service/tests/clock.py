from datetime import UTC, datetime


def fixed_utc_now() -> datetime:
    return datetime(2026, 1, 1, tzinfo=UTC)
