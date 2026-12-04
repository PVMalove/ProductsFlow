# ruff: noqa: E501
"""Команда и handler оформления заказа (issue #372, D5) — одна локальная
транзакция: quote -> Idempotency-Key check/replay -> Pending Order ->
selection freeze -> reservation_outbox intent, all-or-nothing."""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from kernel_domain.result import Result
from kernel_platform.security import Actor

from contracts.order import OrderView
from core.application.errors import CatalogUnavailableError
from core.application.ports import CatalogQuotePort
from core.application.views import order_view
from core.domain.checkout_fingerprint import compute_fingerprint
from core.domain.entities.cart import Cart
from core.domain.entities.idempotency_key import IdempotencyKeyRecord
from core.domain.entities.order import Order, OrderLine
from core.domain.errors import CartErrors, OrderErrors
from core.domain.unit_of_work import CheckoutUnitOfWork

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CheckoutCommand:
    """DTO для оформления заказа из текущего содержимого Cart вызывающего
    (D2 — checkout не принимает список товаров, только Idempotency-Key).
    `bearer_token` форвардится в Catalog Quote от имени покупателя (D9)."""

    actor: Actor
    idempotency_key: str = field(repr=False)
    bearer_token: str = field(repr=False)


class CheckoutCommandHandler:
    """
    Business Logic Summary

    Context & Purpose: Оформление заказа из текущей серверной корзины вызывающего — авторитетный quote, идемпотентность, частичный async reservation round-trip.
    Validations: Корзина не пуста (иначе Result-ошибка); Idempotency-Key с изменившимся fingerprint конфликтует (Result-ошибка); недоступный/отказавший Catalog поднимает CatalogUnavailableError — ничего не персистится (D1).
    Side Effects: Идентичный повтор (user_id, Idempotency-Key) возвращает существующий Order без повторного quote (D2). Иначе: создаёт Order, блокирует строки корзины (Cart.lock_for_checkout), пишет Idempotency-Key запись и reservation_outbox intent — всё в одной транзакции (D5).
    """

    def __init__(
        self,
        uow: CheckoutUnitOfWork,
        catalog: CatalogQuotePort,
        clock: Callable[[], datetime],
    ) -> None:
        self._uow = uow
        self._catalog = catalog
        self._clock = clock

    async def execute(self, command: CheckoutCommand) -> Result[OrderView]:
        async with self._uow:
            cart = await self._uow.carts.get_locked_for_user(command.actor.id)
            if cart is None or not cart.lines:
                logger.warning(
                    "Checkout отклонён: user_id=%s корзина пуста", command.actor.id
                )
                return Result[OrderView].fail(OrderErrors.empty_cart())

            fingerprint = compute_fingerprint(cart.lines)
            existing = await self._uow.idempotency_keys.get(
                command.actor.id, command.idempotency_key
            )
            if existing is not None:
                if existing.request_fingerprint != fingerprint:
                    logger.warning(
                        "Checkout отклонён: Idempotency-Key уже использован "
                        "с другим содержимым корзины (user_id=%s)",
                        command.actor.id,
                    )
                    return Result[OrderView].fail(
                        OrderErrors.idempotency_key_conflict()
                    )

                order = await self._uow.orders.get_by_id(existing.order_id)
                assert order is not None, (
                    "idempotency_keys.order_id ссылается на существующий Order"
                )
                logger.info(
                    "Checkout: повтор запроса для order_id=%s",
                    order.id,
                )
                return Result[OrderView].ok(order_view(order))

            if cart.has_locked_lines():
                # issue #372 (code-review fix): другой, ещё не терминальный
                # заказ уже держит Checkout Selection этой корзины —
                # `lock_for_checkout` ниже иначе молча переназначил бы
                # блокировку на новый заказ (см. code-review report,
                # blocker "re-locking cart lines already owned by a
                # still-pending order").
                logger.warning(
                    "Checkout отклонён: корзина user_id=%s уже заблокирована "
                    "другим незавершённым заказом",
                    command.actor.id,
                )
                return Result[OrderView].fail(CartErrors.line_locked())

            quoted_lines = await quote_lines(self._catalog, cart, command.bearer_token)
            order = await commit_checkout(
                self._uow, command, cart, quoted_lines, fingerprint, self._clock()
            )

        logger.info(
            "Checkout создал order_id=%s user_id=%s lines=%d",
            order.id,
            command.actor.id,
            len(order.lines),
        )
        return Result[OrderView].ok(order_view(order))


async def quote_lines(
    catalog: CatalogQuotePort, cart: Cart, bearer_token: str
) -> list[OrderLine]:
    items = [(line.product_id, line.quantity) for line in cart.lines]
    quotes = await catalog.get_quotes(items, bearer_token=bearer_token)
    if (
        quotes is None
        or [(line.product_id, line.quantity) for line in quotes] != items
        or any(line.unit_price_kopecks < 0 for line in quotes)
    ):
        logger.warning(
            "Catalog не вернул корректные котировки для %d позиций", len(items)
        )
        raise CatalogUnavailableError
    return [
        OrderLine(
            id=uuid.uuid4(),
            product_id=line.product_id,
            quantity=line.quantity,
            unit_price_kopecks=line.unit_price_kopecks,
        )
        for line in quotes
    ]


async def commit_checkout(
    uow: CheckoutUnitOfWork,
    command: CheckoutCommand,
    cart: Cart,
    quoted_lines: list[OrderLine],
    fingerprint: str,
    now: datetime,
    *,
    payment_method_token: str | None = None,
) -> Order:
    order = Order.create(
        uuid.uuid4(),
        user_id=command.actor.id,
        lines=quoted_lines,
        created_at=now,
        payment_method_token=payment_method_token,
    )
    cart.lock_for_checkout(order_id=order.id)
    await uow.orders.save(order)
    await uow.idempotency_keys.save(
        IdempotencyKeyRecord(
            user_id=command.actor.id,
            key=command.idempotency_key,
            request_fingerprint=fingerprint,
            order_id=order.id,
            created_at=now,
        )
    )
    await uow.carts.save(cart)
    await uow.saga_command_outbox.enqueue(order_id=order.id, lines=quoted_lines)
    await uow.commit()
    return order
