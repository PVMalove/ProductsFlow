import uuid
from dataclasses import dataclass
from typing import Any

from kernel_domain.domain_event import DomainEvent

from core.domain.events.inventory_event_type import InventoryEventType


@dataclass(frozen=True, kw_only=True)
class InventoryAdjusted(DomainEvent):
    """Аудитируемая корректировка остатка (ADR 0016, issue #367). Сегодня
    без подписчиков — цена canon-parity с транзакционным outbox, окупится
    с появлением order-service/reservation (см. Trade-offs архитектурного
    брифа #367)."""

    aggregate_type: str = InventoryEventType.STOCK_ADJUSTED.aggregate_type
    event_type: str = InventoryEventType.STOCK_ADJUSTED.wire_name

    product_id: uuid.UUID
    delta: int
    quantity_after: int

    def aggregate_id(self) -> uuid.UUID:
        return self.product_id

    def to_payload(self) -> dict[str, Any]:
        return {
            "product_id": str(self.product_id),
            "delta": self.delta,
            "quantity_after": self.quantity_after,
        }
