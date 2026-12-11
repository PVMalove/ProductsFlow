import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from kernel_platform.outbox.publisher import LeasedOutboxPublisher
from kernel_platform.outbox.records import OutboxRecord

NOW = datetime(2026, 1, 1, tzinfo=UTC)


class Outbox:
    def __init__(self) -> None:
        self.claim_id: UUID | None = None
        self.completed: list[OutboxRecord] = []

    async def claim(
        self, limit: int, now: datetime, lease_id: UUID, lease_until: datetime
    ) -> list[OutboxRecord]:
        assert limit == 50
        assert now == NOW
        assert lease_until > now
        self.claim_id = lease_id
        return [
            OutboxRecord(
                id=record_id,
                aggregate_type="Order",
                aggregate_id=UUID(int=1),
                event_type="order.placed.v1",
                payload={},
                occurred_at=NOW,
                published_at=None,
                attempts=0,
                next_attempt_at=lease_until,
            )
            for record_id in (1, 2)
        ]

    async def complete(self, lease_id: UUID, messages: Sequence[OutboxRecord]) -> None:
        assert lease_id == self.claim_id
        self.completed = list(messages)


class Transport:
    def __init__(self, *, cancel: bool = False) -> None:
        self._cancel = cancel

    async def publish(self, record: OutboxRecord) -> bool:
        if record.id == 1:
            return True
        if self._cancel:
            raise asyncio.CancelledError
        raise TimeoutError


async def test_publish_records_confirms_and_schedules_retry() -> None:
    outbox = Outbox()
    publisher = LeasedOutboxPublisher(outbox, Transport(), clock=lambda: NOW)
    assert await publisher.run_once() == 2
    confirmed, retry = outbox.completed
    assert confirmed.published_at == NOW
    assert confirmed.next_attempt_at is None
    assert retry.published_at is None
    assert retry.attempts == 1
    assert retry.next_attempt_at == NOW + timedelta(seconds=1)


async def test_publish_saves_confirmed_prefix_on_cancellation() -> None:
    outbox = Outbox()
    publisher = LeasedOutboxPublisher(outbox, Transport(cancel=True), clock=lambda: NOW)
    with pytest.raises(asyncio.CancelledError):
        await publisher.run_once()
    assert [row.id for row in outbox.completed] == [1]
