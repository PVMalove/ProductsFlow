"""Read-only Storefront product cards and their keyset cursor."""

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from contracts.product import ProductView
from core.application.cursor_encoding import (
    decode_cursor_fields,
    encode_cursor_fields,
    utc_cursor_datetime,
)


class CardSort(StrEnum):
    NEWEST = "newest"
    PRICE_ASC = "price_asc"
    PRICE_DESC = "price_desc"
    POPULAR = "popular"


@dataclass(frozen=True)
class CardCursor:
    product_id: uuid.UUID
    value: datetime | int | float | Decimal


@dataclass(frozen=True)
class CardQuery:
    limit: int
    sort: CardSort
    category: str | None = None
    min_price: Decimal | float | None = None
    max_price: Decimal | float | None = None
    only_in_stock: bool = False
    after: CardCursor | None = None


@dataclass(frozen=True)
class PublicCard:
    product: ProductView
    in_stock: bool
    image_s3_key: str | None = None


@dataclass(frozen=True)
class CardPage:
    items: list[PublicCard]
    next_cursor: str | None


class CardReader(Protocol):
    async def get_by_ids(
        self, product_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, PublicCard]: ...
    async def list(self, query: CardQuery) -> CardPage: ...


def encode_cursor(cursor: CardCursor, sort: CardSort) -> str:
    value = cursor.value
    if isinstance(value, datetime):
        return encode_cursor_fields(
            sort.value,
            utc_cursor_datetime(value).isoformat(timespec="microseconds"),
            cursor.product_id,
        )
    return encode_cursor_fields(sort.value, value, cursor.product_id)


def decode_cursor(token: str, sort: CardSort) -> CardCursor:
    try:
        value, product_id = decode_cursor_fields(token, sort.value, use_decimal=True)
        if sort is CardSort.NEWEST:
            if not isinstance(value, str):
                raise ValueError
            return CardCursor(
                product_id, utc_cursor_datetime(datetime.fromisoformat(value))
            )
        if sort is CardSort.POPULAR:
            if type(value) is not int or not 0 <= value < 2**63:
                raise ValueError
            return CardCursor(product_id, value)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float, Decimal))
            or not math.isfinite(value)
            or value < 0
        ):
            raise ValueError
        return CardCursor(product_id, value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("invalid_cursor") from exc
