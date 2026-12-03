"""Framework-independent контракт вывода Order (issue #372, ADR 0002) —
application-хендлеры возвращают его, HTTP только сериализует. Не несёт
`saga_step` — внутренний Saga Step не раскрывается клиенту (ADR 0016:7)."""

import uuid
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class OrderLineView:
    id: uuid.UUID
    product_id: uuid.UUID
    quantity: int
    unit_price_kopecks: int


@dataclass(frozen=True)
class OrderView:
    id: uuid.UUID
    status: str
    failure_reason: str | None
    lines: list[OrderLineView]
    created_at: datetime
