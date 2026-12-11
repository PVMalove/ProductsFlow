"""Пишущая сторона outbox исходящих команд Saga (issue #372, D6; issue #375,
D3; issue #376, D3; issue #377, D3).

Порт и репозиторий названы по содержимому — все исходящие команды Saga, не
только `inventory.reserve.v1` (issue #376, R6). Физическая таблица сохраняет
имя `reservation_outbox` от #372: её переименование — миграция схемы (naming
debt R5 брифа #375); `ReservationOutboxModel`/`ReservationOutboxPublisher`
названы по таблице. Тип команды и wire-payload — забота этого модуля:
доменный порт называет только намерение."""

import uuid
from typing import Any

from order_contracts.saga import (
    ALLOCATE_COMMAND_TYPE,
    AUTHORIZE_COMMAND_TYPE,
    CAPTURE_COMMAND_TYPE,
    LOOKUP_CAPTURE_COMMAND_TYPE,
    RELEASE_COMMAND_TYPE,
    RESERVE_COMMAND_TYPE,
    VOID_COMMAND_TYPE,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.application.ports import CaptureReconciliationOutbox
from core.domain.entities.order import OrderLine
from infrastructure.db.entity_configurations.models import ReservationOutboxModel


class SagaCommandOutboxRepository:
    """Используется application-handler'ами внутри их транзакции.
    Дренаж/публикация — забота отдельного `ReservationOutboxPublisher` (не
    этого класса), тот же разрыв, что generic `OutboxPublisher` vs доменные
    `add_domain_event`."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def enqueue(self, *, order_id: uuid.UUID, lines: list[OrderLine]) -> None:
        self._add(
            order_id=order_id,
            command_type=RESERVE_COMMAND_TYPE,
            payload={
                "order_id": str(order_id),
                "lines": [
                    {
                        "product_id": str(line.product_id),
                        "quantity": line.quantity,
                        "unit_price_kopecks": line.unit_price_kopecks,
                    }
                    for line in lines
                ],
            },
        )

    async def enqueue_authorization(
        self, *, order_id: uuid.UUID, amount_kopecks: int, payment_method_token: str
    ) -> None:
        # Ключи payload — ровно те, что читает payment-service's
        # `handle_authorize_command` (`amount`, `payment_method_token`).
        self._add(
            order_id=order_id,
            command_type=AUTHORIZE_COMMAND_TYPE,
            payload={
                "amount": amount_kopecks,
                "payment_method_token": payment_method_token,
            },
        )

    async def enqueue_release(self, *, order_id: uuid.UUID) -> None:
        # inventory-service's `inventory.release.v1` читает только `order_id`.
        self._add(
            order_id=order_id,
            command_type=RELEASE_COMMAND_TYPE,
            payload={"order_id": str(order_id)},
        )

    async def enqueue_allocation(self, *, order_id: uuid.UUID) -> None:
        # inventory-service's `inventory.allocate.v1` читает только `order_id`.
        self._add(
            order_id=order_id,
            command_type=ALLOCATE_COMMAND_TYPE,
            payload={"order_id": str(order_id)},
        )

    async def enqueue_capture(
        self, *, order_id: uuid.UUID, authorization_id: uuid.UUID
    ) -> None:
        # payment-service's `payment.capture.v1` читает только
        # `authorization_id`; idempotency key capture — `command_id` строки.
        self._add(
            order_id=order_id,
            command_type=CAPTURE_COMMAND_TYPE,
            payload={"authorization_id": str(authorization_id)},
        )

    async def get_capture_command_id(self, *, order_id: uuid.UUID) -> uuid.UUID | None:
        identifiers = (
            await self.session.scalars(
                select(ReservationOutboxModel.id)
                .where(
                    ReservationOutboxModel.order_id == order_id,
                    ReservationOutboxModel.command_type == CAPTURE_COMMAND_TYPE,
                )
                .limit(2)
            )
        ).all()
        return identifiers[0] if len(identifiers) == 1 else None

    async def enqueue_capture_lookup(
        self, *, order_id: uuid.UUID, capture_command_id: uuid.UUID
    ) -> None:
        pending = await self.session.scalar(
            select(ReservationOutboxModel.id)
            .where(
                ReservationOutboxModel.order_id == order_id,
                ReservationOutboxModel.command_type == LOOKUP_CAPTURE_COMMAND_TYPE,
                ReservationOutboxModel.published_at.is_(None),
            )
            .limit(1)
        )
        if pending is None:
            capture = await self.session.get(ReservationOutboxModel, capture_command_id)
            payload = {"idempotency_key": str(capture_command_id)}
            if capture is not None and capture.order_id == order_id:
                authorization_id = capture.payload.get("authorization_id")
                if isinstance(authorization_id, str):
                    payload["authorization_id"] = authorization_id
            self._add(
                order_id=order_id,
                command_type=LOOKUP_CAPTURE_COMMAND_TYPE,
                payload=payload,
            )

    async def is_capture_lookup(
        self, *, order_id: uuid.UUID, command_id: uuid.UUID
    ) -> bool:
        found = await self.session.scalar(
            select(ReservationOutboxModel.id).where(
                ReservationOutboxModel.id == command_id,
                ReservationOutboxModel.order_id == order_id,
                ReservationOutboxModel.command_type == LOOKUP_CAPTURE_COMMAND_TYPE,
            )
        )
        return found is not None

    async def enqueue_void(
        self, *, order_id: uuid.UUID, authorization_id: uuid.UUID
    ) -> None:
        # payment-service's `payment.void.v1` читает только
        # `authorization_id`; idempotency key void — `command_id` строки.
        self._add(
            order_id=order_id,
            command_type=VOID_COMMAND_TYPE,
            payload={"authorization_id": str(authorization_id)},
        )

    def _add(
        self, *, order_id: uuid.UUID, command_type: str, payload: dict[str, Any]
    ) -> None:
        self.session.add(
            ReservationOutboxModel(
                id=uuid.uuid4(),
                order_id=order_id,
                command_type=command_type,
                payload=payload,
            )
        )


_saga_command_outbox_repository_implementation: type[CaptureReconciliationOutbox] = (
    SagaCommandOutboxRepository
)
