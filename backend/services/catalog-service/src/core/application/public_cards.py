"""Read-only Storefront product cards and their keyset cursor."""

import base64
import json
import math
import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from contracts.product import ProductView


class CardSort(StrEnum):
    NEWEST = "newest"
    PRICE_ASC = "price_asc"
    PRICE_DESC = "price_desc"
    POPULAR = "popular"


@dataclass(frozen=True)
class CardCursor:
    product_id: uuid.UUID
    value: datetime | int | float


@dataclass(frozen=True)
class CardQuery:
    limit: int
    sort: CardSort
    category: str | None = None
    min_price: float | None = None
    max_price: float | None = None
    only_in_stock: bool = False
    after: CardCursor | None = None


@dataclass(frozen=True)
class PublicCard:
    product: ProductView
    in_stock: bool


@dataclass(frozen=True)
class CardPage:
    items: list[PublicCard]
    next_cursor: str | None


def encode_cursor(cursor: CardCursor, sort: CardSort) -> str:
    value = cursor.value
    data = [
        sort.value,
        value.isoformat() if isinstance(value, datetime) else value,
        str(cursor.product_id),
    ]
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode("ascii")


def decode_cursor(token: str, sort: CardSort) -> CardCursor:
    if not 1 <= len(token) <= 512:
        raise ValueError("invalid_cursor")
    try:
        kind, value, product_id = json.loads(
            base64.b64decode(token, altchars=b"-_", validate=True)
        )
        if kind != sort:
            raise ValueError
        if sort is CardSort.NEWEST:
            value = datetime.fromisoformat(value)
            if value.tzinfo is not None:
                raise ValueError
        elif sort is CardSort.POPULAR:
            if type(value) is not int or not 0 <= value < 2**63:
                raise ValueError
        elif type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError
        return CardCursor(product_id=uuid.UUID(product_id), value=value)
    except (ValueError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError("invalid_cursor") from exc
