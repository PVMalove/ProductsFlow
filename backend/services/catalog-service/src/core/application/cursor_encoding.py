"""Wire encoding shared by the .NET and Python Catalog cursor formats."""

import base64
import math
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import msgspec
import simplejson

_MAX_TOKEN_LENGTH = 512
_ENCODER = msgspec.json.Encoder(decimal_format="number")


def encode_cursor_fields(
    sort: str, value: str | float | int | Decimal, product_id: UUID
) -> str:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Invalid cursor number")
    if isinstance(value, Decimal) and not value.is_finite():
        raise ValueError("Invalid cursor number")
    raw = _ENCODER.encode((sort, value, product_id))
    return base64.urlsafe_b64encode(raw).decode("ascii")


def decode_cursor_fields(
    token: str, expected_sort: str, *, use_decimal: bool = False
) -> tuple[object, UUID]:
    if not 1 <= len(token) <= _MAX_TOKEN_LENGTH:
        raise ValueError("Invalid cursor length")
    encoded = token.encode("ascii")
    raw = base64.b64decode(
        encoded + b"=" * (-len(encoded) % 4), altchars=b"-_", validate=True
    )
    fields = simplejson.loads(raw.decode("utf-8"), use_decimal=use_decimal)
    if not isinstance(fields, list) or len(fields) != 3 or fields[0] != expected_sort:
        raise ValueError("Invalid cursor fields or sort")

    product_id_raw = fields[2]
    if not isinstance(product_id_raw, str):
        raise ValueError("Invalid cursor product ID")
    product_id = UUID(product_id_raw)
    if str(product_id) != product_id_raw.lower():
        raise ValueError("Invalid cursor product ID format")
    return fields[1], product_id


def utc_cursor_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)
