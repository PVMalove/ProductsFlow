"""Фейковый UoW checkout для юнит-тестов CheckoutCommandHandler (ADR 0006,
issue #372)."""

from typing import Any
from uuid import UUID

from test_support.unit_of_work import FakeUnitOfWork

from core.domain.repositories import CustomerPrivacyRepository


class FakeCustomerPrivacyRepository:
    def __init__(self) -> None:
        self.deleted: set[UUID] = set()

    async def allow_checkout(self, customer_id: UUID) -> bool:
        return customer_id not in self.deleted

    async def record_deletion(self, customer_id: UUID) -> bool:
        if customer_id in self.deleted:
            return False
        self.deleted.add(customer_id)
        return True

    async def forget_checkout_keys(self, customer_id: UUID) -> None:
        pass


class FakeCheckoutUnitOfWork(FakeUnitOfWork):
    def __init__(
        self,
        *,
        carts: Any,
        orders: Any,
        idempotency_keys: Any,
        saga_command_outbox: Any,
    ) -> None:
        super().__init__()
        self.customers: CustomerPrivacyRepository = FakeCustomerPrivacyRepository()
        self.carts = carts
        self.orders = orders
        self.idempotency_keys = idempotency_keys
        self.saga_command_outbox = saga_command_outbox
