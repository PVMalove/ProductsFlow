"""Public Catalog reads for the storefront channels."""

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from contracts.catalog import CatalogItem, ProductDetails, ProductSummary


class CatalogSort(StrEnum):
    NEWEST = "newest"
    PRICE_ASC = "price_asc"
    PRICE_DESC = "price_desc"
    POPULAR = "popular"


class SearchSort(StrEnum):
    RELEVANCE = "relevance"
    NEWEST = "newest"
    PRICE_ASC = "price_asc"
    PRICE_DESC = "price_desc"


@dataclass(frozen=True)
class CatalogFilters:
    category: str | None
    min_price_minor: int | None
    max_price_minor: int | None
    limit: int
    after: str | None


@dataclass(frozen=True)
class Page[T]:
    items: list[T]
    next_cursor: str | None


class CatalogGateway(Protocol):
    async def list_products(
        self, filters: CatalogFilters, sort: CatalogSort, *, only_in_stock: bool
    ) -> Page[CatalogItem]: ...

    async def get_product(self, product_id: uuid.UUID) -> ProductDetails: ...

    async def search(
        self, query: str, filters: CatalogFilters, sort: SearchSort
    ) -> Page[ProductSummary]: ...


class CatalogFailure(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
