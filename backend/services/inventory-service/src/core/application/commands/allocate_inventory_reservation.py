# ruff: noqa: E501
"""Команда и handler для `inventory.allocate.v1` (issue #373, ADR 0016) —
message-driven use case, тот же приём, что `release_inventory_reservation.py`:
никакого UoW/`.commit()`. В отличие от release, allocate НЕ трогает
`InventoryRepository` вовсе — `Inventory.reserved` уже учитывает живой резерв
независимо от ACTIVE/ALLOCATED (архитектурное решение issue #373), поэтому
хендлер зависит только от `ReservationRepository` — сама сигнатура
конструктора доказывает отсутствие побочного эффекта на остаток."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from core.domain.repositories import ReservationRepository
from core.domain.reservation_status import ReservationStatus


@dataclass(frozen=True)
class AllocateInventoryReservationCommand:
    order_id: uuid.UUID


class AllocateInventoryReservationCommandHandler:
    """
    Business Logic Summary

    Context & Purpose: Переводит живой резерв заказа целиком из ACTIVE в ALLOCATED.
    Validations: несуществующий, просроченный или неактивный резерв — no-op, не исключение (легитимный повтор не должен уехать в DLQ).
    Side Effects: `Reservation` переходит в ALLOCATED (+ `InventoryAllocated` в outbox через `save()`). `Inventory.reserved` не меняется.
    """

    def __init__(
        self,
        reservation_repo: ReservationRepository,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._reservation_repo = reservation_repo
        self._clock = clock

    async def execute(self, command: AllocateInventoryReservationCommand) -> bool:
        reservation = await self._reservation_repo.get_by_order_id(command.order_id)
        if reservation is None:
            return False
        if reservation.status is ReservationStatus.ALLOCATED:
            return True

        result = reservation.allocate(now=self._clock())
        if result.is_err:
            return False

        await self._reservation_repo.save(reservation)
        return True
