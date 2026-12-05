"""Разрывает связь заказов с удалённым покупателем."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from core.application.saga_compensation import compensate_cancelled_order
from core.domain.unit_of_work import CustomerDeletionUnitOfWork


@dataclass(frozen=True)
class ApplyCustomerDeletionCommand:
    customer_id: UUID
    anonymized_at: datetime


class ApplyCustomerDeletionCommandHandler:
    def __init__(self, uow: CustomerDeletionUnitOfWork) -> None:
        self._uow = uow

    async def execute(self, command: ApplyCustomerDeletionCommand) -> None:
        async with self._uow:
            if not await self._uow.customers.record_deletion(command.customer_id):
                return
            orders = await self._uow.orders.get_locked_for_customer(command.customer_id)
            for order in orders:
                cancelled = order.anonymize(at=command.anonymized_at)
                await self._uow.orders.save(order)
                if cancelled:
                    await compensate_cancelled_order(
                        order, self._uow.saga_command_outbox
                    )
            await self._uow.customers.forget_checkout_keys(command.customer_id)
            await self._uow.commit()
