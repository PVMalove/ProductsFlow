from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from contracts.catalog import Money


class CartLine(BaseModel):
    line_id: UUID
    product_id: UUID
    quantity: int
    locked: bool
    unavailable_reason: str | None


class Cart(BaseModel):
    cart_id: UUID | None
    cart_version: UUID | None
    has_locked_lines: bool
    lines: list[CartLine]


class CheckoutQuote(BaseModel):
    cart_version: UUID
    total: Money


class OrderLine(BaseModel):
    line_id: UUID
    product_id: UUID
    quantity: int
    unit_price: Money


class Order(BaseModel):
    order_id: UUID
    status: Literal["pending", "completed", "cancelled", "expired", "failed"]
    created_at: datetime
    total: Money
    failure_code: str | None
    lines: list[OrderLine]
