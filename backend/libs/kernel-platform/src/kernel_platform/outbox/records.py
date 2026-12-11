from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True)
class OutboxRecord:
    id: int
    aggregate_type: str
    aggregate_id: UUID
    event_type: str
    payload: dict[str, object]
    occurred_at: datetime
    published_at: datetime | None
    attempts: int
    next_attempt_at: datetime | None
    trace_context: str | None = None


class LeasedOutbox(Protocol):
    async def claim(
        self, limit: int, now: datetime, lease_id: UUID, lease_until: datetime
    ) -> list[OutboxRecord]: ...

    async def complete(
        self,
        lease_id: UUID,
        messages: Sequence[OutboxRecord],  # noqa
    ) -> None: ...


class OutboxRetentionPruner(Protocol):
    @property
    def target_name(self) -> str: ...

    async def prune_published(
        self,
        older_than: datetime,  # noqa
        limit: int,  # noqa
    ) -> int: ...


def validate_lease(
    limit: int, now: datetime, lease_id: UUID, lease_until: datetime
) -> None:
    if (
        limit < 1
        or not lease_id.int
        or now.utcoffset() is None
        or lease_until.utcoffset() is None
        or lease_until <= now
    ):
        raise ValueError(
            "A positive batch size and a future, identified lease are required"
        )
