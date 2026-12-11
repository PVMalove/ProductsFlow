"""Реализация транзакционной границы cart/checkout на SQLAlchemy."""

from persistence_postgres.unit_of_work import SqlAlchemyUnitOfWork
from sqlalchemy.ext.asyncio import AsyncSession

from core.domain.repositories import (
    CartRepository,
    CustomerPrivacyRepository,
    IdempotencyKeyRepository,
    OrderRepository,
    SagaCommandOutboxRepository,
)
from core.domain.unit_of_work import (
    CartUnitOfWork,
    CheckoutUnitOfWork,
    CustomerDeletionUnitOfWork,
    OrderCancellationUnitOfWork,
)
from infrastructure.db.cart_repository import CartRepository as SqlCartRepository
from infrastructure.db.customer_privacy import SqlCustomerPrivacyRepository
from infrastructure.db.idempotency_key_repository import (
    IdempotencyKeyRepository as SqlIdempotencyKeyRepository,
)
from infrastructure.db.order_repository import OrderRepository as SqlOrderRepository
from infrastructure.db.saga_command_outbox_repository import (
    SagaCommandOutboxRepository as SqlSagaCommandOutboxRepository,
)


class SqlOrderServiceUnitOfWork(SqlAlchemyUnitOfWork):
    """Единый UoW сервиса order. Один конкретный класс удовлетворяет
    `CartUnitOfWork` (issue #369), `CheckoutUnitOfWork` (issue #372, D5) и
    `OrderCancellationUnitOfWork` (issue #377, D5) — все репозитории делят
    одну сессию/транзакцию, отдельный класс на каждый Protocol был бы чистой
    дупликацией переиспользуемой bookkeeping-обвязки."""

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)
        self.carts: CartRepository = SqlCartRepository(session)
        self.customers: CustomerPrivacyRepository = SqlCustomerPrivacyRepository(
            session
        )
        self.orders: OrderRepository = SqlOrderRepository(session)
        self.idempotency_keys: IdempotencyKeyRepository = SqlIdempotencyKeyRepository(
            session
        )
        self.saga_command_outbox: SagaCommandOutboxRepository = (
            SqlSagaCommandOutboxRepository(session)
        )


_cart_unit_of_work_implementation: type[CartUnitOfWork] = SqlOrderServiceUnitOfWork
_checkout_unit_of_work_implementation: type[CheckoutUnitOfWork] = (
    SqlOrderServiceUnitOfWork
)
_order_cancellation_unit_of_work_implementation: type[OrderCancellationUnitOfWork] = (
    SqlOrderServiceUnitOfWork
)


_customer_deletion_unit_of_work_implementation: type[CustomerDeletionUnitOfWork] = (
    SqlOrderServiceUnitOfWork
)
