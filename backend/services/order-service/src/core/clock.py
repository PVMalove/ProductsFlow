from datetime import UTC, datetime


def utc_now() -> datetime:
    """Возвращает текущее время для процессов Order."""
    return datetime.now(UTC)
