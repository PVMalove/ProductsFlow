"""Общие шаги компенсации Saga для command-handler'ов order (issue #377)."""

from core.domain.entities.order import Order, OrderSagaStep
from core.domain.repositories import SagaCommandOutboxRepository


async def void_stored_authorization(
    order: Order, outbox: SagaCommandOutboxRepository
) -> None:
    """Ставит intent `payment.void.v1` для авторизации, сохранённой в Order
    (в том числе только что записанной `record_late_authorization`); без
    авторизации — ничего."""
    if order.payment_authorization_id is not None:
        await outbox.enqueue_void(
            order_id=order.id, authorization_id=order.payment_authorization_id
        )


async def compensate_cancelled_order(
    order: Order, outbox: SagaCommandOutboxRepository
) -> None:
    await void_stored_authorization(order, outbox)
    if order.saga_step is OrderSagaStep.COMPENSATING:
        await outbox.enqueue_release(order_id=order.id)
