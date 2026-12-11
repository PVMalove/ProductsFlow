from datetime import UTC, datetime, timedelta

from kernel_platform.outbox.settings import OutboxRetentionOptions

from observability_core.outbox_retention import OutboxRetentionCleanup


class BatchPruner:
    target_name = "test.outbox"

    def __init__(self, results: list[int]) -> None:
        self.results = iter(results)
        self.calls: list[tuple[datetime, int]] = []

    async def prune_published(self, older_than: datetime, limit: int) -> int:
        self.calls.append((older_than, limit))
        return next(self.results)


async def test_cleanup_stops_at_max_batches_or_the_first_partial_batch() -> None:
    now = datetime.now(UTC)
    first = BatchPruner([50, 50])
    second = BatchPruner([7])
    options = OutboxRetentionOptions(batch_size=50, max_batches=2)
    cleanup = OutboxRetentionCleanup([first, second], options, clock=lambda: now)

    assert await cleanup.run_once() == 107
    batch = (now - timedelta(days=7), 50)
    assert first.calls == [batch, batch]
    assert second.calls == [batch]


async def test_disabled_cleanup_skips_pruning() -> None:
    pruner = BatchPruner([])
    cleanup = OutboxRetentionCleanup([pruner], OutboxRetentionOptions(enabled=False))

    assert await cleanup.run_once() == 0
    assert not pruner.calls
