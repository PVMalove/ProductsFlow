import base64
import json
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest

from core.application.catalog_list_cursor import decode_catalog_cursor
from core.application.cursor_encoding import encode_cursor_fields
from core.application.public_cards import (
    CardCursor,
    CardSort,
    decode_cursor,
    encode_cursor,
)
from core.application.search_cursor import (
    InvalidSearchCursorError,
    ProductSortOption,
    decode_search_cursor,
)
from core.domain.repositories import ProductListSortOption

_PRODUCT_ID = UUID("00112233-4455-6677-8899-aabbccddeeff")
_DOTNET_NEWEST = (
    "WyJuZXdlc3QiLCIyMDI2LTEyLTEyVDEyOjQ1OjMwLjEyMzQ1NiIs"
    "IjAwMTEyMjMzLTQ0NTUtNjY3Ny04ODk5LWFhYmJjY2RkZWVmZiJd"
)
_DOTNET_PRICE = (
    "WyJwcmljZV9hc2MiLDQyLjUwLCIwMDExMjIzMy00NDU1LTY2NzctODg5OS1hYWJiY2NkZGVlZmYiXQ=="
)


def test_dotnet_card_cursor_normalizes_utc_and_preserves_precision() -> None:
    utc_timestamp = datetime(2026, 12, 12, 12, 45, 30, 123456, tzinfo=UTC)
    local_timestamp = utc_timestamp.astimezone(timezone(timedelta(hours=4)))
    assert encode_cursor(CardCursor(_PRODUCT_ID, local_timestamp), CardSort.NEWEST) == (
        _DOTNET_NEWEST
    )
    assert decode_cursor(_DOTNET_NEWEST, CardSort.NEWEST) == (
        CardCursor(_PRODUCT_ID, utc_timestamp.replace(tzinfo=None))
    )


def test_card_and_regular_list_accept_dotnet_price_without_base64_padding() -> None:
    token = _DOTNET_PRICE.rstrip("=")
    assert decode_cursor(token, CardSort.PRICE_ASC) == CardCursor(_PRODUCT_ID, 42.5)
    cursor = decode_catalog_cursor(token, expected_sort=ProductListSortOption.PRICE_ASC)
    assert cursor.product_id == _PRODUCT_ID
    assert cursor.sort_value == 42.5


@pytest.mark.parametrize("invalid_value", [True, "1.3", float("nan"), float("inf")])
def test_search_rejects_invalid_sort_values_before_using_the_opensearch_client(
    invalid_value: object,
) -> None:
    data = json.dumps(["relevance", invalid_value, str(_PRODUCT_ID)])
    token = base64.urlsafe_b64encode(data.encode()).decode()
    with pytest.raises(InvalidSearchCursorError):
        decode_search_cursor(token, expected_sort=ProductSortOption.RELEVANCE)


def test_legacy_search_cursor_with_padded_json_is_still_readable() -> None:
    data = json.dumps(["relevance", 1.3, str(_PRODUCT_ID)])
    token = base64.urlsafe_b64encode(data.encode()).decode()
    cursor = decode_search_cursor(token, expected_sort=ProductSortOption.RELEVANCE)
    assert cursor.product_id == _PRODUCT_ID
    assert cursor.sort_value == 1.3


def test_price_cursor_preserves_decimal_scale_and_dotnet_wire_format() -> None:
    assert (
        encode_cursor_fields("price_asc", Decimal("42.50"), _PRODUCT_ID)
        == _DOTNET_PRICE
    )


@pytest.mark.parametrize(
    "value", [float("nan"), float("inf"), Decimal("NaN"), Decimal("-Infinity")]
)
def test_cannot_encode_non_finite_cursor(value: float | Decimal) -> None:
    with pytest.raises(ValueError):
        encode_cursor_fields("price_asc", value, _PRODUCT_ID)
