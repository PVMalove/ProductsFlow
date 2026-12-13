"""Wire encoding shared by the .NET and Python Catalog cursor formats."""

import base64
import json
from datetime import UTC, datetime
from uuid import UUID

_MAX_TOKEN_LENGTH = 512


def encode_cursor_fields(sort: str, value: str | float | int, product_id: UUID) -> str:
    raw = json.dumps(
        [sort, value, str(product_id)], allow_nan=False, separators=(",", ":")
    )
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def decode_cursor_fields(token: str, expected_sort: str) -> tuple[object, UUID]:
    if not 1 <= len(token) <= _MAX_TOKEN_LENGTH:
        raise ValueError("Invalid cursor length")
    encoded = token.encode("ascii")
    raw = base64.b64decode(
        encoded + b"=" * (-len(encoded) % 4), altchars=b"-_", validate=True
    )
    fields = json.loads(raw.decode("utf-8"))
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
