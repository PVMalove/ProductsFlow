import enum
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol, runtime_checkable

from kernel_domain.result import Result
from kernel_platform.pagination import PageInfo

from core.domain.entities.product import Product
from core.domain.product_image import ProductImage
from core.domain.value_objects.product_id import ProductId


class ProductListSortOption(enum.StrEnum):
    NEWEST = "newest"
    PRICE_ASC = "price_asc"
    PRICE_DESC = "price_desc"


@dataclass(frozen=True)
class CatalogListCursor:
    sort: ProductListSortOption
    sort_value: datetime | Decimal | float
    product_id: uuid.UUID


@dataclass(frozen=True)
class ProductPage:
    items: list[Product]
    page_info: PageInfo


@runtime_checkable
class ProductRepository(Protocol):
    """Контракт персистентности агрегата Product (ADR 0006)."""

    async def create(
        self,
        *,
        name: str,
        description: str,
        price: Decimal | float,
        category: str,
        user_id: uuid.UUID,
    ) -> Result[Product]: ...

    async def get_by_id(self, product_id: ProductId) -> Product | None: ...

    async def update(
        self,
        product_id: ProductId,
        *,
        name: str | None = None,
        description: str | None = None,
        price: Decimal | float | None = None,
        category: str | None = None,
    ) -> Result[Product] | None: ...

    async def activate(self, product_id: ProductId) -> Result[Product] | None: ...

    async def deactivate(self, product_id: ProductId) -> Result[Product] | None: ...

    async def delete(self, product_id: ProductId) -> Product | None: ...

    async def lock_for_image_mutation(self, product_id: ProductId) -> bool: ...

    async def get_product_image(self, product_id: ProductId) -> ProductImage | None: ...

    async def get_product_images_by_ids(
        self, product_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, ProductImage]: ...

    async def upsert_product_image(
        self,
        product_id: ProductId,
        *,
        s3_key: str,
        content_type: str,
        size_bytes: int,
        actor_user_id: uuid.UUID,
    ) -> ProductImage: ...

    async def delete_product_image(
        self, product_id: ProductId, *, actor_user_id: uuid.UUID
    ) -> None: ...

    async def list(
        self,
        *,
        limit: int,
        after: CatalogListCursor | None = None,
        before: CatalogListCursor | None = None,
        category: str | None = None,
        min_price: Decimal | float | None = None,
        max_price: Decimal | float | None = None,
        sort: ProductListSortOption = ProductListSortOption.NEWEST,
    ) -> ProductPage: ...
