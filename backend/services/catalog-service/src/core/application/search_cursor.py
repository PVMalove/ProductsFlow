# ruff: noqa: E501
"""Непрозрачный `search_after`-курсор публичного поиска (issue #291).

В отличие от общего keyset-курсора `kernel_platform.pagination` (всегда
`(created_at, id)`), позиция в поиске зависит от текущей сортировки —
релевантность, цена или новизна каждая используют своё поле. Курсор несёт
и режим сортировки, и её значение на границе страницы, и Product ID как
обязательный тай-брейкер (ADR-декларация epic #283)."""

import enum
import math
import uuid
from dataclasses import dataclass

from core.application.cursor_encoding import decode_cursor_fields, encode_cursor_fields


class ProductSortOption(enum.StrEnum):
    RELEVANCE = "relevance"
    PRICE_ASC = "price_asc"
    PRICE_DESC = "price_desc"
    NEWEST = "newest"


def resolve_search_sort(
    query: str | None, sort: ProductSortOption | None
) -> ProductSortOption:
    """Selects the public search default without overriding an explicit sort."""
    if sort is not None:
        return sort
    return (
        ProductSortOption.RELEVANCE
        if query and query.strip()
        else ProductSortOption.NEWEST
    )


@dataclass(frozen=True)
class SearchCursor:
    """Keyset-позиция публичного поиска — граница текущей сортировки плюс
    Product ID, тай-брейкер, завершающий OpenSearch `search_after` (issue #291)."""

    sort: ProductSortOption
    sort_value: float
    product_id: uuid.UUID


class InvalidSearchCursorError(ValueError):
    """Курсор поиска повреждён или закодирован под другую сортировку."""


def encode_search_cursor(cursor: SearchCursor) -> str:
    """Кодирует позицию поиска в непрозрачный курсор (см. `decode_search_cursor`)."""
    return encode_cursor_fields(cursor.sort.value, cursor.sort_value, cursor.product_id)


def decode_search_cursor(
    token: str, *, expected_sort: ProductSortOption
) -> SearchCursor:
    """Декодирует курсор, выданный `encode_search_cursor`.

    Raises:
        InvalidSearchCursorError: курсор повреждён, либо закодирован под
            сортировку, отличную от `expected_sort` (issue #291 acceptance
            criterion — смешанные cursor-параметры отклоняются)."""
    try:
        value, product_id = decode_cursor_fields(token, expected_sort.value)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise ValueError
        return SearchCursor(expected_sort, float(value), product_id)
    except (ValueError, TypeError, OverflowError) as exc:
        raise InvalidSearchCursorError("Некорректный курсор поиска") from exc
