from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
from uuid import UUID

import msgspec
from fastapi import APIRouter, Depends, Query, Request, Response
from kernel_platform.http.envelope import ApiResponse
from kernel_platform.http.errors import ApiError
from observability.http_cache import apply_public_cache, compute_weak_etag

from contracts.product_card import CatalogProductCardView
from core.application.card_queries import CatalogCardQueries
from core.application.public_cards import CardQuery, CardSort, decode_cursor
from core.application.tenant_scope import get_catalog_tenant
from core.container import Container, resolve
from hosts.http_api.auth import AuthDependencies
from infrastructure.read_model.reader import RoutedCardReader
from infrastructure.read_model.routing import (
    CatalogFallbackCapacityExceeded,
    CatalogShardUnassigned,
)

_encoder = msgspec.json.Encoder(decimal_format="number")


def _cached(
    request: Request,
    data: CatalogProductCardView | list[CatalogProductCardView],
    ttl: int,
    meta: dict[str, object] | None = None,
) -> Response:
    # Encode the public DTOs directly. Decimal must stay a JSON number.
    body = _encoder.encode({"data": data, "meta": meta or {}})
    response = Response(body, media_type="application/json")
    cached = apply_public_cache(
        request.headers,
        response,
        etag=compute_weak_etag(body),
        max_age_seconds=ttl,
        stale_while_revalidate_seconds=2 * ttl,
        vary_by_authorization=True,
    )
    result = cached or response
    result.headers.append("Vary", "X-Catalog-Tenant")
    return result


def build_router(graph: Container, auth: AuthDependencies) -> APIRouter:
    router = APIRouter(
        prefix="/api/v1/catalog/cards",
        tags=["cards"],
        dependencies=[Depends(auth.optional)],
    )

    @asynccontextmanager
    async def reader() -> AsyncIterator[CatalogCardQueries]:
        if not (
            graph.config.catalog_read_model_database_url()
            or graph.config.catalog_read_model_sharding()
        ):
            raise ApiError(
                status_code=503,
                code="cards_unavailable",
                message="Витрина не настроена",
            )
        shards = await resolve(graph.card_router)
        try:
            yield CatalogCardQueries(
                RoutedCardReader(shards, get_catalog_tenant()), sign
            )
        except CatalogShardUnassigned:
            raise ApiError(
                status_code=400,
                code="invalid_catalog_tenant",
                message="Неизвестный арендатор",
            ) from None
        except CatalogFallbackCapacityExceeded:
            raise ApiError(
                status_code=503, code="cards_unavailable", message="Витрина перегружена"
            ) from None

    async def sign(key: str) -> str:
        storage = await resolve(graph.storage)
        url = await storage.build_presigned_url(
            graph.config.minio_bucket_name_product(), key
        )
        return url

    @router.get("", response_model=ApiResponse[list[CatalogProductCardView]])
    async def list_cards(
        request: Request,
        limit: int = Query(20, ge=1, le=100),
        category: str | None = None,
        min_price: Decimal | None = Query(None, ge=0),
        max_price: Decimal | None = Query(None, ge=0),
        only_in_stock: bool = False,
        sort: CardSort = CardSort.NEWEST,
        after: str | None = None,
    ) -> Response:
        if min_price is not None and max_price is not None and min_price > max_price:
            raise ApiError(
                status_code=422,
                code="invalid_price_range",
                message="Некорректный диапазон цен",
            )
        try:
            cursor = decode_cursor(after, sort) if after is not None else None
        except ValueError:
            raise ApiError(
                status_code=422, code="invalid_cursor", message="Некорректный курсор"
            ) from None
        query = CardQuery(
            limit, sort, category, min_price, max_price, only_in_stock, cursor
        )
        async with reader() as source:
            rows, token = await source.page(query)
        return _cached(
            request,
            rows,
            15,
            meta={"next_cursor": token, "has_more": token is not None},
        )

    @router.get("/{product_id}", response_model=ApiResponse[CatalogProductCardView])
    async def get_card(request: Request, product_id: UUID) -> Response:
        async with reader() as source:
            row = await source.get(product_id)
        if row is None:
            raise ApiError(
                status_code=404, code="product_not_found", message="Товар не найден"
            )
        return _cached(request, row, 30)

    return router
