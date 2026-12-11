"""Optional, bounded retention loop for processed outbox messages."""

import asyncio
import logging
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta

from kernel_platform.outbox.records import OutboxRetentionPruner
from kernel_platform.outbox.settings import OutboxRetentionOptions
from opentelemetry import metrics

logger = logging.getLogger(__name__)
_meter = metrics.get_meter("ProductsFlow.Outbox.Retention")
_pruned_rows = _meter.create_counter("outbox.retention.pruned_rows", unit="{row}")


class OutboxRetentionCleanup:
    def __init__(
        self,
        pruners: Iterable[OutboxRetentionPruner],
        options: OutboxRetentionOptions,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._pruners = tuple(pruners)
        self._options = options
        self._clock = clock

    async def run_once(self) -> int:
        if not self._options.enabled:
            return 0
        cutoff = self._clock() - timedelta(days=self._options.retention_days)
        total = 0
        for pruner in self._pruners:
            for _ in range(self._options.max_batches):
                pruned = await pruner.prune_published(cutoff, self._options.batch_size)
                if pruned:
                    _pruned_rows.add(pruned, {"target": pruner.target_name})
                    total += pruned
                if pruned < self._options.batch_size:
                    break
        return total

    async def run(self) -> None:
        while True:
            await asyncio.sleep(self._options.interval_minutes * 60)
            try:
                await self.run_once()
            except Exception:
                logger.exception("Outbox retention pass failed")
