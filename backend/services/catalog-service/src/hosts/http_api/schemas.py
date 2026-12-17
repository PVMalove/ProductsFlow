import uuid
from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import Query, UploadFile
from kernel_platform.pagination import (
    DEFAULT_PAGE_LIMIT,
    MAX_PAGE_LIMIT,
)
from pydantic import BaseModel, BeforeValidator, WithJsonSchema
from pydantic_core import PydanticKnownError

from core.application.catalog_list_cursor import (
    InvalidCatalogCursorError,
    decode_catalog_cursor,
)
from core.application.commands import (
    ActivateProductCommand,
    CreateProductCommand,
    DeactivateProductCommand,
    DeleteProductCommand,
    DeleteProductImageCommand,
    UpdateProductCommand,
    UpsertProductImageCommand,
)
from core.application.errors import (
    ProductImageTooLargeError,
    ProductImageUnsupportedMediaTypeError,
    ProductListCursorConflictError,
    ProductListInvalidCursorError,
    ProductSearchInvalidCursorError,
)
from core.application.ports import Actor
from core.application.queries import (
    GetCheckoutQuoteQuery,
    GetProductAuditQuery,
    GetProductImageQuery,
    GetProductQuery,
    ListProductsQuery,
    SearchProductsQuery,
)
from core.application.search_cursor import (
    InvalidSearchCursorError,
    ProductSortOption,
    decode_search_cursor,
    resolve_search_sort,
)
from core.domain.image_content_type import ImageContentType
from core.domain.product_image import MAX_PRODUCT_IMAGE_BYTES
from core.domain.repositories import ProductListSortOption


def _price_input(value: object) -> object:
    # Keep the original v1 validation error for malformed numeric strings.
    if isinstance(value, str):
        try:
            return Decimal(value)
        except InvalidOperation as exc:
            raise PydanticKnownError("float_parsing") from exc
    return value


PriceInput = Annotated[
    Decimal, BeforeValidator(_price_input), WithJsonSchema({"type": "number"})
]


class ProductCreateRequest(BaseModel):
    name: str
    description: str = ""
    price: PriceInput
    category: str

    def to_command(self, *, actor: Actor) -> CreateProductCommand:
        return CreateProductCommand(
            actor=actor,
            name=self.name,
            description=self.description,
            price=self.price,
            category=self.category,
        )


class ProductUpdateRequest(BaseModel):
    """Все поля опциональны — `PATCH` частичный, отсутствующее поле не
    трогается (`exclude_unset` внутри `to_command`, CONTEXT.md «Обновление
    товара»)."""

    name: str | None = None
    description: str | None = None
    price: PriceInput | None = None
    category: str | None = None

    def to_command(
        self, *, product_id: uuid.UUID, actor: Actor
    ) -> UpdateProductCommand:
        return UpdateProductCommand(
            product_id=product_id,
            actor=actor,
            **self.model_dump(exclude_unset=True),
        )


class ProductActivateRequest(BaseModel):
    """Path-bound — без JSON body, `product_id` приходит из URL."""

    product_id: uuid.UUID

    def to_command(self, *, actor: Actor) -> ActivateProductCommand:
        return ActivateProductCommand(product_id=self.product_id, actor=actor)


class ProductDeactivateRequest(BaseModel):
    product_id: uuid.UUID

    def to_command(self, *, actor: Actor) -> DeactivateProductCommand:
        return DeactivateProductCommand(product_id=self.product_id, actor=actor)


class ProductDeleteRequest(BaseModel):
    product_id: uuid.UUID

    def to_command(self, *, actor: Actor) -> DeleteProductCommand:
        return DeleteProductCommand(product_id=self.product_id, actor=actor)


class ProductGetRequest(BaseModel):
    """Path-bound — без JSON body, `product_id` приходит из URL."""

    product_id: uuid.UUID

    def to_query(self, *, actor: Actor | None) -> GetProductQuery:
        return GetProductQuery(product_id=self.product_id, actor=actor)


class ProductQuoteRequest(BaseModel):
    """Path-bound `product_id` + required query `quantity` (issue #366) — GET,
    чтобы не давать клиенту канал передать цену. `quantity`-валидация —
    доменная (`CatalogErrors.invalid_quantity`), не Pydantic-уровня, поэтому
    здесь нет `ge=1`."""

    product_id: uuid.UUID
    quantity: int = Query(...)

    def to_query(self, *, actor: Actor) -> GetCheckoutQuoteQuery:
        return GetCheckoutQuoteQuery(
            product_id=self.product_id, quantity=self.quantity, actor=actor
        )


class ProductListRequest(BaseModel):
    """Query-bound — без path/body, `limit`/`after`/`before`/`sort` приходят из
    query-строки (issue #221, #344)."""

    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT)
    after: str | None = Query(default=None)
    before: str | None = Query(default=None)
    category: str | None = Query(default=None)
    min_price: Decimal | None = Query(default=None, ge=0)
    max_price: Decimal | None = Query(default=None, ge=0)
    sort: ProductListSortOption = Query(default=ProductListSortOption.NEWEST)

    def to_query(self) -> ListProductsQuery:
        if self.after is not None and self.before is not None:
            raise ProductListCursorConflictError
        try:
            after_cursor = (
                decode_catalog_cursor(self.after, expected_sort=self.sort)
                if self.after is not None
                else None
            )
            before_cursor = (
                decode_catalog_cursor(self.before, expected_sort=self.sort)
                if self.before is not None
                else None
            )
        except InvalidCatalogCursorError as exc:
            raise ProductListInvalidCursorError from exc
        return ListProductsQuery(
            limit=self.limit,
            after=after_cursor,
            before=before_cursor,
            category=self.category,
            min_price=self.min_price,
            max_price=self.max_price,
            sort=self.sort,
        )


class ProductSearchRequest(BaseModel):
    """Public catalog/search request with an optional bounded text query plus
    optional category/price filters, sort, and `search_after` cursor
    pagination (issue #291)."""

    q: str | None = Query(default=None, min_length=2, max_length=100)
    category: str | None = Query(default=None)
    min_price: float | None = Query(default=None, ge=0)
    max_price: float | None = Query(default=None, ge=0)
    sort: ProductSortOption | None = Query(default=None)
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT)
    after: str | None = Query(default=None)

    def to_query(self) -> SearchProductsQuery:
        sort = resolve_search_sort(self.q, self.sort)
        cursor = None
        if self.after is not None:
            try:
                cursor = decode_search_cursor(self.after, expected_sort=sort)
            except InvalidSearchCursorError as exc:
                raise ProductSearchInvalidCursorError from exc
        return SearchProductsQuery(
            q=self.q,
            category=self.category,
            min_price=self.min_price,
            max_price=self.max_price,
            sort=sort,
            limit=self.limit,
            cursor=cursor,
        )


class ProductAuditRequest(BaseModel):
    """Path-bound — без JSON body, `product_id` приходит из URL."""

    product_id: uuid.UUID

    def to_query(self, *, actor: Actor) -> GetProductAuditQuery:
        return GetProductAuditQuery(product_id=self.product_id, actor=actor)


class ProductImageGetRequest(BaseModel):
    """Path-bound — без JSON body, `product_id` приходит из URL."""

    product_id: uuid.UUID

    def to_query(self, *, actor: Actor | None) -> GetProductImageQuery:
        return GetProductImageQuery(product_id=self.product_id, actor=actor)


class ProductImageDeleteRequest(BaseModel):
    """Path-bound — без JSON body, `product_id` приходит из URL."""

    product_id: uuid.UUID

    def to_command(self, *, actor: Actor) -> DeleteProductImageCommand:
        return DeleteProductImageCommand(product_id=self.product_id, actor=actor)


class ProductImageUploadRequest(BaseModel):
    """Path-bound — `product_id` приходит из URL; сам multipart-файл не
    Pydantic-поле (FastAPI требует `UploadFile` отдельным параметром роута),
    но вся его транспортная валидация (тип, размер) всё равно инкапсулирована
    здесь, а не в роутере."""

    product_id: uuid.UUID

    async def to_command(
        self, *, file: UploadFile, actor: Actor
    ) -> UpsertProductImageCommand:
        content_type = ImageContentType.try_from_name(file.content_type)
        if content_type is None:
            raise ProductImageUnsupportedMediaTypeError
        body = await file.read(MAX_PRODUCT_IMAGE_BYTES + 1)
        if len(body) > MAX_PRODUCT_IMAGE_BYTES:
            raise ProductImageTooLargeError
        return UpsertProductImageCommand(
            product_id=self.product_id,
            actor=actor,
            body=body,
            content_type=content_type.wire_name,
        )

    def to_query(self, *, actor: Actor) -> GetProductImageQuery:
        """Строит последующий read-side query для того же `product_id` —
        роутер перечитывает View через `GetProductImageQueryHandler` после
        коммита upsert'а (разделение command/query, см. `product_images.py`)."""
        return GetProductImageQuery(product_id=self.product_id, actor=actor)
