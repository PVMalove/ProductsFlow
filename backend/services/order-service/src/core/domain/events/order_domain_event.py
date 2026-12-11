import uuid
from dataclasses import dataclass
from typing import Any

from kernel_domain.domain_event import DomainEvent

from core.domain.events.order_event_type import OrderEventType


@dataclass(frozen=True)
class SoldOrderItem:
    product_id: uuid.UUID
    quantity: int


@dataclass(frozen=True, kw_only=True)
class OrderCompleted(DomainEvent):
    """Факт успешного завершения Saga checkout (issue #376, D2): capture
    подтверждён, Order `COMPLETED`. Версия — суффикс `.v1` routing key
    (платформенная конвенция). Outbox сохраняет время доменного события
    и добавляет trace context.

    Payload нарочно минимален и не несёт `user_id` или иных данных
    покупателя (ADR 0016): `correlation_id` — `str(order_id)`, как у всех
    сообщений Saga; `causation_id` — `causation_id` входящего
    `payment.captured.v1`, то есть UUID команды списания или сверки этого Order."""

    aggregate_type: str = "Order"
    event_type: str = OrderEventType.COMPLETED.wire_name

    order_id: uuid.UUID
    causation_id: uuid.UUID
    items: tuple[SoldOrderItem, ...]

    def aggregate_id(self) -> uuid.UUID:
        return self.order_id

    def to_payload(self) -> dict[str, Any]:
        return {
            "order_id": str(self.order_id),
            "correlation_id": str(self.order_id),
            "causation_id": str(self.causation_id),
            "completed_at": self.occurred_on_utc.isoformat(),
            "items": [
                {"product_id": str(item.product_id), "quantity": item.quantity}
                for item in self.items
            ],
        }
