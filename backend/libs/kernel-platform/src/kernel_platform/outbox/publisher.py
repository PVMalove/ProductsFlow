import asyncio
import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Protocol
from uuid import uuid4

from opentelemetry import metrics

from kernel_platform.outbox.records import LeasedOutbox, OutboxRecord
from kernel_platform.outbox.settings import (
    DEFAULT_BATCH_SIZE,
    DEFAULT_PUBLISH_TIMEOUT_SECONDS,
    compute_backoff,
)

_logger = logging.getLogger(__name__)
_meter = metrics.get_meter("ProductsFlow.Kernel.Platform.Outbox")
_claim_duration = _meter.create_histogram("outbox.claim.duration_ms", unit="ms")
_publish_duration = _meter.create_histogram("outbox.publish.duration_ms", unit="ms")
_complete_duration = _meter.create_histogram("outbox.complete.duration_ms", unit="ms")
_commit_to_confirm = _meter.create_histogram(
    "outbox.commit_to_confirm.seconds", unit="s"
)
_messages = _meter.create_counter("outbox.messages.total", unit="{message}")


class OutboxTransport(Protocol):
    async def publish(self, record: OutboxRecord) -> bool: ...


class LeasedOutboxPublisher:
    """Release the database locks before contacting the broker."""

    def __init__(
        self,
        outbox: LeasedOutbox,
        transport: OutboxTransport,
        *,
        batch_size: int = DEFAULT_BATCH_SIZE,
        publish_timeout: float = DEFAULT_PUBLISH_TIMEOUT_SECONDS,
        lease_duration: timedelta | None = None,
        record_batch: Callable[[int, int], None] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if batch_size < 1 or publish_timeout <= 0:
            raise ValueError("Batch size and publish timeout must be positive")
        self._outbox = outbox
        self._transport = transport
        self._batch_size = batch_size
        self._publish_timeout = publish_timeout
        self._lease_duration = (
            timedelta(seconds=publish_timeout * batch_size + 30)
            if lease_duration is None
            else lease_duration
        )
        self._clock = clock
        self._record_batch = record_batch

    async def run_once(self) -> int:
        lease_id = uuid4()
        now = self._clock()
        started = perf_counter()
        rows = await self._outbox.claim(
            self._batch_size, now, lease_id, now + self._lease_duration
        )
        _claim_duration.record((perf_counter() - started) * 1_000, {"mode": "leased"})
        completed = []
        partial = False
        try:
            for row in rows:
                completed.append(await self._publish(row))
        except Exception, asyncio.CancelledError:
            partial = True
            raise
        finally:
            if completed:
                started = perf_counter()
                try:
                    async with asyncio.timeout(5 if partial else None):
                        await self._outbox.complete(lease_id, completed)
                    _complete_duration.record(
                        (perf_counter() - started) * 1_000,
                        {"partial": str(partial).lower()},
                    )
                    if self._record_batch is not None:
                        published = sum(
                            row.published_at is not None for row in completed
                        )
                        self._record_batch(published, len(completed) - published)
                    if partial:
                        _messages.add(1, {"outcome": "partial_flush"})
                except Exception:
                    if not partial:
                        raise
                    _logger.exception("Could not save partial outbox batch")
        return len(completed)

    async def _publish(self, row: OutboxRecord) -> OutboxRecord:
        started = perf_counter()
        try:
            async with asyncio.timeout(self._publish_timeout):
                confirmed = await self._transport.publish(row)
        except TimeoutError, OSError:
            confirmed = False

        outcome = {"outcome": "confirmed" if confirmed else "retry"}
        _publish_duration.record((perf_counter() - started) * 1_000, outcome)
        _messages.add(1, outcome)
        now = self._clock()
        if confirmed:
            _commit_to_confirm.record(max((now - row.occurred_at).total_seconds(), 0))
            return replace(row, published_at=now, next_attempt_at=None)

        attempts = row.attempts + 1
        return replace(
            row, attempts=attempts, next_attempt_at=now + compute_backoff(attempts)
        )
