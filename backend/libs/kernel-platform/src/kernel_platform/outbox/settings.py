from dataclasses import dataclass
from datetime import timedelta

EVENTS_EXCHANGE_NAME = "productsflow.events"
DEFAULT_BATCH_SIZE = 50
DEFAULT_PUBLISH_TIMEOUT_SECONDS = 5.0
BACKOFF_BASE_SECONDS = 1.0
BACKOFF_CEILING_SECONDS = 300.0
MAX_BACKOFF_EXPONENT = 64


def compute_backoff(attempts: int) -> timedelta:
    """Calculate the capped exponential delay for a failed attempt."""
    exponent = min(attempts - 1, MAX_BACKOFF_EXPONENT)
    seconds = min(BACKOFF_BASE_SECONDS * 2**exponent, BACKOFF_CEILING_SECONDS)
    return timedelta(seconds=seconds)


@dataclass(frozen=True)
class OutboxRetentionOptions:
    enabled: bool = True
    retention_days: int = 7
    batch_size: int = 1_000
    max_batches: int = 10
    interval_minutes: int = 15

    def __post_init__(self) -> None:
        if not (
            1 <= self.retention_days <= 365
            and 50 <= self.batch_size <= 10_000
            and 1 <= self.max_batches <= 100
            and 1 <= self.interval_minutes <= 1_440
        ):
            raise ValueError("Outbox retention options are outside the supported range")
