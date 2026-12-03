import uuid
from collections.abc import Iterable

from kernel_platform.outbox.drain import drain_events_to_outbox
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domain.entities.order import Order, OrderLine, OrderSagaStep, OrderStatus
from domain.repositories import OrderRepository as OrderRepositoryPort
from infrastructure.db.entity_configurations.models import (
    OrderLineModel,
    OrderModel,
    OrderSagaTransitionModel,
)


class OrderRepository:
    """CRUD для `Order`/`OrderLine` (issue #372). `save` — diff-based, тот же
    приём, что `CartRepository.save` (issue #369): набор строк только
    сокращается после создания (D7), никогда не растёт. issue #376, D5:
    `save` дописывает строку `order_saga_transitions` на создание Order и на
    каждое изменение `(saga_step, status)` — в той же транзакции."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, order_id: uuid.UUID) -> Order | None:
        # Отдаём статус и строки из одного снимка PostgreSQL. Иначе между
        # двумя SELECT обработчик резерва может изменить оба поля заказа.
        result = await self.session.execute(
            select(OrderModel, OrderLineModel)
            .outerjoin(OrderLineModel, OrderLineModel.order_id == OrderModel.id)
            .where(OrderModel.id == order_id)
            .order_by(OrderLineModel.id.asc())
            .execution_options(populate_existing=True)
        )
        rows = result.tuples().all()
        if not rows:
            return None
        return self._to_domain(
            rows[0][0], (line for _, line in rows if line is not None)
        )

    async def get_locked_by_id(self, order_id: uuid.UUID) -> Order | None:
        row = await self.session.scalar(
            select(OrderModel)
            .where(OrderModel.id == order_id)
            .with_for_update()
            # Order уже мог попасть в identity map этой сессии: без refresh
            # guard домена увидел бы состояние до блокировки (issue #377, D2).
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        line_rows = await self.session.scalars(
            select(OrderLineModel)
            .where(OrderLineModel.order_id == row.id)
            .order_by(OrderLineModel.id.asc())
        )
        return self._to_domain(row, line_rows)

    async def save(self, order: Order) -> None:
        existing_row = await self.session.scalar(
            select(OrderModel).where(OrderModel.id == order.id)
        )
        if existing_row is None:
            self.session.add(
                OrderModel(
                    id=order.id,
                    user_id=order.user_id,
                    status=order.status.value,
                    saga_step=order.saga_step.value,
                    failure_reason=order.failure_reason,
                    created_at=order.created_at,
                    payment_authorization_id=order.payment_authorization_id,
                )
            )
            self._journal_transition(order)
        else:
            # issue #376, D5: сравнение — ДО присваивания новых значений.
            if (existing_row.saga_step, existing_row.status) != (
                order.saga_step.value,
                order.status.value,
            ):
                self._journal_transition(order)
            existing_row.status = order.status.value
            existing_row.saga_step = order.saga_step.value
            existing_row.failure_reason = order.failure_reason
            existing_row.payment_authorization_id = order.payment_authorization_id

        existing_line_rows = {
            row.id: row
            for row in (
                await self.session.scalars(
                    select(OrderLineModel).where(OrderLineModel.order_id == order.id)
                )
            ).all()
        }
        domain_line_ids = {line.id for line in order.lines}
        for row_id, row in existing_line_rows.items():
            if row_id not in domain_line_ids:
                await self.session.delete(row)

        for line in order.lines:
            if line.id not in existing_line_rows:
                self.session.add(
                    OrderLineModel(
                        id=line.id,
                        order_id=order.id,
                        product_id=line.product_id,
                        quantity=line.quantity,
                        unit_price_kopecks=line.unit_price_kopecks,
                    )
                )

        # issue #376, D6: доменные события (`order.completed.v1`) попадают в
        # `outbox_messages` той же транзакцией, что и переход Order.
        await drain_events_to_outbox(self.session, order)

    def _journal_transition(self, order: Order) -> None:
        self.session.add(
            OrderSagaTransitionModel(
                order_id=order.id,
                saga_step=order.saga_step.value,
                status=order.status.value,
            )
        )

    @staticmethod
    def _to_domain(row: OrderModel, line_rows: Iterable[OrderLineModel]) -> Order:
        return Order.reconstitute(
            row.id,
            user_id=row.user_id,
            status=OrderStatus(row.status),
            saga_step=OrderSagaStep(row.saga_step),
            lines=[
                OrderLine(
                    id=line_row.id,
                    product_id=line_row.product_id,
                    quantity=line_row.quantity,
                    unit_price_kopecks=line_row.unit_price_kopecks,
                )
                for line_row in line_rows
            ],
            failure_reason=row.failure_reason,
            created_at=row.created_at,
            payment_authorization_id=row.payment_authorization_id,
        )


# Статическая структурная проверка (мирует `cart_repository.py`).
_order_repository_implementation: type[OrderRepositoryPort] = OrderRepository
