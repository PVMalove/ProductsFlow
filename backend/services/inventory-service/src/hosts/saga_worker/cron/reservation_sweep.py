# ruff: noqa: E501
"""TTL-sweep для просроченных резервов (issue #370, D6) — periodic
polling-loop, мирует форму `outbox_worker.py`'s цикла (try/except +
`asyncio.sleep` на ошибке). Одна транзакция на просроченный `Reservation`
(не батч на весь sweep-проход) — `ReservationRepository.claim_expired()`
делает `SELECT ... FOR UPDATE SKIP LOCKED`, переиспользует тот же
`ReleaseInventoryReservationCommandHandler`, что и явный manual-release
(D1/D8: единый структурный эффект, различённый только `reason`)."""

import asyncio
import logging
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.application.commands.release_inventory_reservation import (
    ReleaseInventoryReservationCommand,
)
from core.container import Container
from infrastructure.metrics.cqrs import observe
from infrastructure.metrics.saga import InventorySagaMetrics

logger = logging.getLogger(__name__)


async def run_once(
    session_factory: async_sessionmaker[AsyncSession],
    graph: Container,
    *,
    now: datetime,
    metrics: InventorySagaMetrics | None = None,
) -> int:
    """Освободить до batch_limit резервов, фиксируя каждый отдельно."""
    released = 0
    for _ in range(graph.config.inventory_reservation_sweep_batch_limit()):
        async with session_factory() as session:
            async with session.begin():
                reservation_repo = graph.message_reservations(session=session)
                expired = await reservation_repo.claim_expired(now=now, limit=1)
                if not expired:
                    return released

                handler = graph.release(
                    inventory_repo__session=session, reservation_repo=reservation_repo
                )
                released_lines = await handler.execute(
                    ReleaseInventoryReservationCommand(
                        order_id=expired[0].id, reason="expired"
                    )
                )
        released += 1
        if metrics is not None:
            metrics.observe_expiry(released_lines)
    return released


async def run(
    session_factory: async_sessionmaker[AsyncSession],
    graph: Container,
    *,
    interval_seconds: float,
    metrics: InventorySagaMetrics | None = None,
) -> None:
    while True:
        try:
            released = await observe(
                "ExpireReservationsCommand",
                "command",
                run_once(
                    session_factory, graph, now=datetime.now(UTC), metrics=metrics
                ),
            )
            if released:
                logger.info(
                    "inventory-worker: TTL sweep released %d expired reservation(s)",
                    released,
                )
        except Exception:
            logger.exception("inventory-worker: reservation TTL sweep pass failed")
        await asyncio.sleep(interval_seconds)
