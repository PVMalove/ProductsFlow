"""Координирует сверку списания под блокировкой строки заказа."""

import logging
import uuid

from core.application.commands.apply_capture_result import ApplyCaptureResultCommand
from core.application.ports import CaptureReconciliationOutbox
from core.application.saga_compensation import void_stored_authorization
from core.domain.entities.order import Order, OrderSagaStep
from core.domain.repositories import OrderRepository

logger = logging.getLogger(__name__)


class ReconcileCaptureHandler:
    def __init__(
        self, orders: OrderRepository, outbox: CaptureReconciliationOutbox
    ) -> None:
        self._orders = orders
        self._outbox = outbox

    async def apply_unknown(self, command: ApplyCaptureResultCommand) -> None:
        order = await self._orders.get_locked_by_id(command.order_id)
        if (
            order is None
            or order.saga_step is not OrderSagaStep.AWAITING_CAPTURE
            or order.payment_authorization_id != command.authorization_id
        ):
            return

        capture_id = await self._outbox.get_capture_command_id(order_id=order.id)
        if capture_id == command.causation_id:
            await self.request_lookup(order, capture_id=capture_id)

    async def request_lookup(
        self, order: Order, *, capture_id: uuid.UUID | None = None
    ) -> None:
        if order.start_capture_reconciliation():
            await self._orders.save(order)
        if order.saga_step is not OrderSagaStep.PENDING_RECONCILIATION:
            return

        if capture_id is None:
            capture_id = await self._outbox.get_capture_command_id(order_id=order.id)
        if capture_id is None:
            logger.warning("Capture command unavailable for order_id=%s", order.id)
            return
        await self._outbox.enqueue_capture_lookup(
            order_id=order.id, capture_command_id=capture_id
        )

    async def apply_not_found(self, command: ApplyCaptureResultCommand) -> None:
        order = await self._orders.get_locked_by_id(command.order_id)
        if order is None or order.saga_step is not OrderSagaStep.PENDING_RECONCILIATION:
            return
        if not await self._outbox.is_capture_lookup(
            order_id=order.id, command_id=command.causation_id
        ):
            return
        if not order.confirm_capture_absence(authorization_id=command.authorization_id):
            return

        await self._orders.save(order)
        await void_stored_authorization(order, self._outbox)
        await self._outbox.enqueue_release(order_id=order.id)
