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

from sqlalchemy.ext.asyncio import AsyncSession

from core.domain.entities.order import OrderLine
from core.domain.repositories import (
    SagaCommandOutboxRepository as SagaCommandOutboxRepositoryPort,
)
from infrastructure.db.entity_configurations.models import ReservationOutboxModel

RESERVE_COMMAND_TYPE = "inventory.reserve.v1"
AUTHORIZE_COMMAND_TYPE = "payment.authorize.v1"
RELEASE_COMMAND_TYPE = "inventory.release.v1"
ALLOCATE_COMMAND_TYPE = "inventory.allocate.v1"
CAPTURE_COMMAND_TYPE = "payment.capture.v1"
VOID_COMMAND_TYPE = "payment.void.v1"
# Все типы, которые order-worker публикует — для объявления command-топологии.
COMMAND_TYPES = (
    RESERVE_COMMAND_TYPE,
    AUTHORIZE_COMMAND_TYPE,
    RELEASE_COMMAND_TYPE,
    ALLOCATE_COMMAND_TYPE,
    CAPTURE_COMMAND_TYPE,
    VOID_COMMAND_TYPE,
)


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
                    {"product_id": str(line.product_id), "quantity": line.quantity}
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


_saga_command_outbox_repository_implementation: type[
    SagaCommandOutboxRepositoryPort
] = SagaCommandOutboxRepository
