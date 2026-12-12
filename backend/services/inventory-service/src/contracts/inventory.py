"""Framework-independent контракт вывода для команд inventory (ADR 0002) —
application-хендлеры возвращают его, HTTP только сериализует."""

import uuid
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class InventoryView:
    product_id: uuid.UUID
    quantity: int


@dataclass(frozen=True)
class StockView:
    product_id: uuid.UUID
    quantity: int
    reserved: int
    available: int


@dataclass(frozen=True)
class StockProjectionView(StockView):
    projection_version: int
    updated_at_utc: datetime


@dataclass(frozen=True)
class ReservationProjectionLine:
    product_id: uuid.UUID
    requested_quantity: int
    status: str


@dataclass(frozen=True)
class ReservationProjectionView:
    order_id: uuid.UUID
    status: str
    expires_at_utc: datetime
    lines: tuple[ReservationProjectionLine, ...]
    projection_version: int
    updated_at_utc: datetime
