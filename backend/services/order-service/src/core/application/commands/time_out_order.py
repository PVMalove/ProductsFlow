"""Применяет просроченный шаг заказа внутри уже открытой транзакции."""

from core.application.saga_compensation import void_stored_authorization
from core.domain.entities.order import Order, OrderSagaStep
from core.domain.repositories import (
    CartRepository,
    OrderRepository,
    SagaCommandOutboxRepository,
)


class TimeOutOrderCommandHandler:
    def __init__(
        self,
        orders: OrderRepository,
        carts: CartRepository,
        outbox: SagaCommandOutboxRepository,
    ) -> None:
        self._orders = orders
        self._carts = carts
        self._outbox = outbox

    async def execute(self, order: Order) -> None:
        if not order.time_out_before_capture():
            return

        await self._orders.save(order)
        if order.saga_step is OrderSagaStep.RESERVATION_TIMED_OUT:
            cart = await self._carts.get_locked_by_order(order.id)
            if cart is not None:
                cart.unlock_all(order_id=order.id)
                await self._carts.save(cart)
            return

        await void_stored_authorization(order, self._outbox)
        await self._outbox.enqueue_release(order_id=order.id)
