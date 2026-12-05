import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from kernel_domain.result import Result

from contracts.order import OrderView
from core.application.checkout_quote import cart_error, quote_lines, total_minor
from core.application.commands.checkout import (
    CheckoutCommand,
    commit_checkout,
)
from core.application.ports import CatalogQuotePort
from core.application.views import order_view
from core.domain.errors import OrderErrors
from core.domain.unit_of_work import CheckoutUnitOfWork

_REPLAY_WINDOW = timedelta(days=7)


@dataclass(frozen=True)
class CheckoutConfirmation:
    cart_version: uuid.UUID
    expected_total: int
    payment_method_token: str = field(repr=False)

    def fingerprint(self) -> str:
        data = [
            str(self.cart_version),
            self.expected_total,
            "RUB",
            self.payment_method_token,
        ]
        return "v2:" + hashlib.sha256(json.dumps(data).encode()).hexdigest()


@dataclass(frozen=True)
class CheckoutExecution:
    order: OrderView
    replayed: bool = False


class ConfirmedCheckoutHandler:
    def __init__(
        self,
        uow: CheckoutUnitOfWork,
        catalog: CatalogQuotePort,
        clock: Callable[[], datetime],
    ) -> None:
        self._uow = uow
        self._catalog = catalog
        self._clock = clock

    async def execute(
        self, command: CheckoutCommand, confirmation: CheckoutConfirmation
    ) -> Result[CheckoutExecution]:
        fingerprint = confirmation.fingerprint()
        async with self._uow:
            if not await self._uow.customers.allow_checkout(command.actor.id):
                return Result[CheckoutExecution].fail(
                    OrderErrors.checkout_customer_deleted()
                )
            replay = await self._replay(command, fingerprint)
            if replay is not None:
                return replay
            snapshot = await self._uow.carts.get_for_user(command.actor.id)
            error = cart_error(snapshot, confirmation.cart_version)
            if error:
                return Result[CheckoutExecution].fail(error)
        assert snapshot is not None

        lines = await quote_lines(self._catalog, snapshot, command.bearer_token)
        async with self._uow:
            if not await self._uow.customers.allow_checkout(command.actor.id):
                return Result[CheckoutExecution].fail(
                    OrderErrors.checkout_customer_deleted()
                )
            cart = await self._uow.carts.get_locked_for_user(command.actor.id)
            replay = await self._replay(command, fingerprint)
            if replay is not None:
                return replay
            error = cart_error(cart, confirmation.cart_version)
            if error:
                return Result[CheckoutExecution].fail(error)
            assert cart is not None
            if total_minor(lines) != confirmation.expected_total:
                return Result[CheckoutExecution].fail(
                    OrderErrors.checkout_total_changed()
                )
            order = await commit_checkout(
                self._uow,
                command,
                cart,
                lines,
                fingerprint,
                self._clock(),
                payment_method_token=confirmation.payment_method_token,
            )
        return Result[CheckoutExecution].ok(CheckoutExecution(order_view(order)))

    async def _replay(
        self, command: CheckoutCommand, fingerprint: str
    ) -> Result[CheckoutExecution] | None:
        row = await self._uow.idempotency_keys.get(
            command.actor.id, command.idempotency_key
        )
        if row is None:
            return None
        if (
            row.request_fingerprint.startswith("v2:")
            and self._clock() >= row.created_at + _REPLAY_WINDOW
        ):
            return Result[CheckoutExecution].fail(OrderErrors.idempotency_key_expired())
        if row.request_fingerprint != fingerprint:
            return Result[CheckoutExecution].fail(
                OrderErrors.idempotency_key_conflict()
            )
        order = await self._uow.orders.get_by_id(row.order_id)
        assert order is not None and order.user_id == command.actor.id
        return Result[CheckoutExecution].ok(
            CheckoutExecution(order_view(order), replayed=True)
        )
