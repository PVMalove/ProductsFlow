# ruff: noqa: E501
"""Команда и handler применения факта `inventory.reserved.v1` (issue #372,
D7) — message-driven use case, мирует inventory's
`ReserveInventoryLinesCommandHandler` (issue #370, D8): чистая функция
`(order_repo, cart_repo, outbox) -> execute(...)`, без UoW/`.commit()` —
транзакцией управляет вызывающий адаптер (`hosts/saga_worker/commands/inventory_event_handler.py`).
issue #375, D6: непустой резерв продолжает Saga intent'ом
`payment.authorize.v1` в той же транзакции. issue #377, D4: команды и
изменения Cart выводятся из итогового состояния Order — отменённый в пути
Order с подтверждёнными строками освобождает резерв вместо авторизации."""

import logging
import uuid
from dataclasses import dataclass

from core.domain.entities.cart import Cart
from core.domain.entities.order import Order, OrderSagaStep
from core.domain.repositories import (
    CartRepository,
    OrderRepository,
    SagaCommandOutboxRepository,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ApplyReservationResultCommand:
    order_id: uuid.UUID
    confirmed_product_ids: frozenset[uuid.UUID]


class ApplyReservationResultCommandHandler:
    """
    Business Logic Summary

    Context & Purpose: Отражает результат async reservation round-trip в Order/Cart; нулевой резерв — терминал Saga, непустой — переход к авторизации платежа (issue #375).
    Validations: Order должен существовать (иначе no-op с warning); Order.apply_reservation_result уже несёт собственный saga_step no-op guard против повторной доставки (D7) — повторный факт не ставит второй authorization intent.
    Side Effects: Нулевой confirmed -> Cart.unlock_all (строки не меняются); частичный/полный confirmed -> Order.lines усечён, intent payment.authorize.v1 на сумму подтверждённых строк, Cart.resolve_partial_reservation (confirmed строки удаляются, недоступные разблокируются с причиной). Order, отменённый пока резерв был в пути (issue #377): подтверждённые строки -> COMPENSATING, intent inventory.release.v1 и тот же Cart.resolve_partial_reservation (строки вернутся по факту release); иначе (пустой резерв у отменённого Order) -> COMPENSATED и Cart.unlock_all; истёкший Order сюда не попадает (Order.expire сразу COMPENSATED, результат отсекает guard шага).
    """

    def __init__(
        self,
        order_repo: OrderRepository,
        cart_repo: CartRepository,
        outbox: SagaCommandOutboxRepository,
        *,
        payment_method_token: str,
    ) -> None:
        self._order_repo = order_repo
        self._cart_repo = cart_repo
        self._outbox = outbox
        self._payment_method_token = payment_method_token

    async def execute(self, command: ApplyReservationResultCommand) -> None:
        order: Order | None = await self._order_repo.get_locked_by_id(command.order_id)
        if order is None:
            logger.warning(
                "Reservation result проигнорирован: order_id=%s не найден",
                command.order_id,
            )
            return

        was_timed_out = order.saga_step is OrderSagaStep.RESERVATION_TIMED_OUT
        applied = order.apply_reservation_result(
            confirmed_product_ids=command.confirmed_product_ids
        )
        if not applied:
            logger.info(
                "Reservation result — no-op: order_id=%s уже покинул "
                "AWAITING_RESERVATION",
                command.order_id,
            )
            return

        await self._order_repo.save(order)

        if was_timed_out:
            if order.saga_step is OrderSagaStep.RELEASING_LATE_RESERVATION:
                await self._outbox.enqueue_release(order_id=order.id)
            return

        if order.saga_step is OrderSagaStep.AWAITING_AUTHORIZATION:
            await self._outbox.enqueue_authorization(
                order_id=command.order_id,
                amount_kopecks=order.authorization_amount_kopecks(),
                payment_method_token=(
                    order.payment_method_token or self._payment_method_token
                ),
            )
        elif order.saga_step is OrderSagaStep.COMPENSATING:
            await self._outbox.enqueue_release(order_id=command.order_id)

        cart: Cart | None = await self._cart_repo.get_locked_by_order(command.order_id)
        if cart is None:
            logger.warning(
                "Reservation result: order_id=%s не заблокировал ни одной "
                "строки Cart (уже разблокирована/удалена?)",
                command.order_id,
            )
            return

        # Подтверждённые строки забраны из Cart в Order: Saga идёт дальше
        # либо (отменённый Order) вернёт их в Cart по факту release.
        if order.saga_step in (
            OrderSagaStep.AWAITING_AUTHORIZATION,
            OrderSagaStep.COMPENSATING,
        ):
            cart.resolve_partial_reservation(
                order_id=command.order_id,
                confirmed_product_ids=command.confirmed_product_ids,
            )
        else:
            cart.unlock_all(order_id=command.order_id)
        await self._cart_repo.save(cart)
