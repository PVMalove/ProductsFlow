from datetime import datetime
from decimal import Decimal

from core.application.cursor_encoding import (
    decode_cursor_fields,
    encode_cursor_fields,
)
from core.domain.repositories import CatalogListCursor, ProductListSortOption


class InvalidCatalogCursorError(ValueError):
    """Некорректный курсор витрины."""


def encode_catalog_cursor(cursor: CatalogListCursor) -> str:
    sort_value = (
        cursor.sort_value.isoformat()
        if isinstance(cursor.sort_value, datetime)
        else cursor.sort_value
    )
    return encode_cursor_fields(cursor.sort.value, sort_value, cursor.product_id)


def _decode_sort_value(
    sort: ProductListSortOption, value: object
) -> datetime | Decimal:
    if sort is ProductListSortOption.NEWEST:
        if not isinstance(value, str):
            raise TypeError("Курсор newest должен содержать дату")
        return datetime.fromisoformat(value)

    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise TypeError("Цена курсора должна быть числом")
    parsed_price = Decimal(value)
    if not parsed_price.is_finite():
        raise ValueError("Цена курсора должна быть конечным числом")
    return parsed_price


def decode_catalog_cursor(
    token: str, *, expected_sort: ProductListSortOption
) -> CatalogListCursor:
    try:
        value, product_id = decode_cursor_fields(
            token, expected_sort.value, use_decimal=True
        )
        return CatalogListCursor(
            sort=expected_sort,
            sort_value=_decode_sort_value(expected_sort, value),
            product_id=product_id,
        )
    except (ValueError, TypeError, OverflowError) as exc:
        raise InvalidCatalogCursorError("Некорректный курсор пагинации") from exc
