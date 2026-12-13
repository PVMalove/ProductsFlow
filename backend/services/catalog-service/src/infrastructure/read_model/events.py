"""RabbitMQ payloads accepted by the isolated card projector."""

import json
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import (
    AfterValidator,
    AliasChoices,
    AwareDatetime,
    BaseModel,
    Field,
    Strict,
    StringConstraints,
)

_MAX_OUTBOX_ID = 2**63 - 1
_MAX_I32 = 2**31 - 1


def _nonempty_uuid(value: UUID) -> UUID:
    if not value.int:
        raise ValueError("An event identifier must be nonzero")
    return value


def _now() -> datetime:
    return datetime.now(UTC)


EventId = Annotated[UUID, AfterValidator(_nonempty_uuid)]
Revision = Annotated[int, Strict(), Field(gt=0, le=_MAX_I32)]
EventVersion = Annotated[int, Strict(), Field(gt=0, le=_MAX_OUTBOX_ID)]
StockCount = Annotated[int, Strict(), Field(ge=0, le=_MAX_I32)]
ShortText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]


def decode_event(body: bytes) -> dict[str, object]:
    if not body or len(body) > 64 * 1024:
        raise ValueError("Card projection event must contain 1 to 65536 bytes")
    try:
        payload: object = json.loads(body, parse_float=Decimal)
    except ValueError, RecursionError:
        raise ValueError("Card projection event contains invalid JSON") from None
    if not isinstance(payload, dict):
        raise ValueError("Card projection event must be a JSON object")

    pending: list[tuple[object, int]] = [(payload, 1)]
    while pending:
        value, depth = pending.pop()
        if isinstance(value, (dict, list)):
            if depth > 16:
                raise ValueError("Card projection event exceeds JSON depth 16")
            children = value.values() if isinstance(value, dict) else value
            pending.extend((item, depth + 1) for item in children)
    return payload


def message_version(message_id: str | None) -> int:
    if (
        message_id is not None
        and len(message_id) <= 19
        and message_id.isascii()
        and message_id.isdecimal()
        and 0 < (value := int(message_id)) <= _MAX_OUTBOX_ID
    ):
        return value
    return 0


class ProductReference(BaseModel):
    product_id: EventId = Field(validation_alias=AliasChoices("product_id", "id"))
    tenant_id: EventId | None = None


class CatalogProductEvent(ProductReference):
    search_revision: Revision


class CatalogSnapshot(CatalogProductEvent):
    user_id: EventId
    name: ShortText
    description: str = ""
    category: ShortText
    price: Annotated[Decimal, Field(gt=0, lt=Decimal("9999999999999999.995"))]
    is_active: Annotated[bool, Strict()] = True
    created_at: AwareDatetime = Field(
        default_factory=_now,
        validation_alias=AliasChoices("created_at_utc", "created_at", "occurred_at"),
    )

    @property
    def status(self) -> str:
        return "active" if self.is_active else "inactive"


class ImageMetadata(ProductReference):
    key: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)
        ]
        | None
    ) = Field(
        default=None,
        validation_alias=AliasChoices("image_s3_key", "s3_key"),
    )
    updated_at: AwareDatetime | None = Field(
        default_factory=_now,
        validation_alias=AliasChoices("updated_at", "occurred_at"),
    )


class InventorySnapshot(BaseModel):
    product_id: EventId
    available: StockCount = Field(
        validation_alias=AliasChoices("available_stock", "available")
    )
    reserved: StockCount = Field(
        default=0, validation_alias=AliasChoices("reserved_stock", "reserved")
    )
    version: EventVersion


class SoldItem(BaseModel):
    product_id: EventId
    quantity: Revision


class OrderSale(BaseModel):
    items: list[SoldItem] = Field(default_factory=list)
    product_id: EventId | None = None
    quantity: Revision | None = None
    outbox_id: EventVersion | None = None
    version: EventVersion | None = None
    sold_at: AwareDatetime = Field(
        default_factory=_now,
        validation_alias=AliasChoices("completed_at", "occurred_at"),
    )

    def quantities(self) -> Counter[UUID]:
        if not self.items:
            if self.product_id is None or self.quantity is None:
                raise ValueError("Order event requires at least one sold item")
            return Counter({self.product_id: self.quantity})

        quantities: Counter[UUID] = Counter()
        for item in self.items:
            quantities[item.product_id] += item.quantity
        if any(quantity > _MAX_I32 for quantity in quantities.values()):
            raise ValueError("Order quantity exceeds the range of the contract")
        return quantities
