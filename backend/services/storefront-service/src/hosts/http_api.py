from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from kernel_platform.http.envelope import ApiResponse
from observability.middleware import RequestContextMiddleware
from pydantic import BaseModel, Field

from contracts.catalog import (
    MAX_MONEY_MINOR,
    CatalogItem,
    ProductDetails,
    ProductSummary,
)
from core.application.catalog import (
    CatalogFailure,
    CatalogFilters,
    CatalogGateway,
    CatalogSort,
    SearchSort,
)
from infrastructure.catalog_rpc import GrpcCatalogGateway, open_channel
from infrastructure.settings import Settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = Settings()
    token = Path(settings.storefront_catalog_token_file).read_text().strip()
    if not token:
        raise RuntimeError("Storefront Catalog service token is empty")
    async with open_channel(
        settings.storefront_catalog_grpc_target,
        settings.storefront_catalog_ca_file,
        production=settings.app_env.lower() in {"prod", "production"},
    ) as channel:
        app.state.catalog = GrpcCatalogGateway(
            channel,
            token,
            settings.storefront_catalog_timeout_seconds,
        )
        yield


def _catalog(request: Request) -> CatalogGateway:
    gateway: CatalogGateway = request.app.state.catalog
    return gateway


CatalogDI = Annotated[CatalogGateway, Depends(_catalog)]


class Filters(BaseModel):
    category: str | None = Field(default=None, min_length=1, max_length=100)
    min_price_minor: int | None = Field(default=None, ge=0, le=MAX_MONEY_MINOR)
    max_price_minor: int | None = Field(default=None, ge=0, le=MAX_MONEY_MINOR)
    limit: int = Field(default=20, ge=1, le=50)
    after: str | None = Field(default=None, min_length=1, max_length=512)

    def to_query(self) -> CatalogFilters:
        if (
            self.min_price_minor is not None
            and self.max_price_minor is not None
            and self.min_price_minor > self.max_price_minor
        ):
            raise CatalogFailure("invalid_price_range", 400)
        return CatalogFilters(
            self.category,
            self.min_price_minor,
            self.max_price_minor,
            self.limit,
            self.after,
        )


class ListFilters(Filters):
    sort: CatalogSort = CatalogSort.NEWEST
    only_in_stock: bool = False


class SearchFilters(Filters):
    q: str = Field(min_length=1, max_length=128)
    sort: SearchSort = SearchSort.RELEVANCE


router = APIRouter()


@router.get("/catalog/products")
async def list_products(
    filters: Annotated[ListFilters, Query()], catalog: CatalogDI
) -> ApiResponse[list[CatalogItem]]:
    page = await catalog.list_products(
        filters.to_query(), filters.sort, only_in_stock=filters.only_in_stock
    )
    return ApiResponse(data=page.items, meta={"next_cursor": page.next_cursor})


@router.get("/catalog/products/{product_id}")
async def get_product(
    product_id: UUID, catalog: CatalogDI
) -> ApiResponse[ProductDetails]:
    if not product_id.int:
        raise CatalogFailure("invalid_product_id", 400)
    return ApiResponse(data=await catalog.get_product(product_id))


@router.get("/catalog/search")
async def search(
    filters: Annotated[SearchFilters, Query()], catalog: CatalogDI
) -> ApiResponse[list[ProductSummary]]:
    query = filters.q.strip()
    if not query:
        raise CatalogFailure("invalid_query", 400)
    page = await catalog.search(query, filters.to_query(), filters.sort)
    return ApiResponse(data=page.items, meta={"next_cursor": page.next_cursor})


_ERRORS = {
    "invalid_request": "Некорректные параметры запроса.",
    "invalid_price_range": "Некорректный диапазон цен.",
    "invalid_product_id": "Некорректный идентификатор товара.",
    "invalid_query": "Некорректный поисковый запрос.",
    "product_not_found": "Товар не найден.",
}


app = FastAPI(title="ProductsFlow Storefront", lifespan=lifespan)
app.add_middleware(RequestContextMiddleware)


@app.exception_handler(CatalogFailure)
async def catalog_error(_request: Request, error: CatalogFailure) -> JSONResponse:
    return JSONResponse(
        status_code=error.status,
        content={
            "error": {
                "code": error.code,
                "message": _ERRORS.get(error.code, "Витрина временно недоступна."),
            }
        },
    )


@app.exception_handler(RequestValidationError)
async def invalid_request(
    request: Request, _error: RequestValidationError
) -> JSONResponse:
    return await catalog_error(request, CatalogFailure("invalid_request", 400))


@app.get("/health/live", include_in_schema=False)
async def live() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(router, prefix="/api/web/v1")
app.include_router(router, prefix="/api/ios/v1")
