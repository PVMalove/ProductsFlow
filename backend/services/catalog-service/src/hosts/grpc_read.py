"""Service-authenticated public storefront reads."""

import hmac
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import NoReturn

import grpc
from contracts_grpc import catalog_read_pb2 as wire
from contracts_grpc.money_pb2 import Money
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from contracts.money import rubles_to_kopecks
from contracts.product import ProductView
from core.application.ports import ProductImageUrlBuilder, ProductSearchPort
from core.application.public_cards import (
    CardQuery,
    CardReader,
    CardSort,
    PublicCard,
    decode_cursor,
)
from core.application.search_cursor import ProductSortOption, decode_search_cursor
from core.application.tenant_scope import (
    CATALOG_TENANT_HEADER,
    bind_catalog_tenant,
    parse_catalog_tenant,
)
from infrastructure.db.public_cards import PublicCardRepository
from infrastructure.read_model.cache import CardCache, CardSourceCapacityExceeded
from infrastructure.read_model.reader import PostgresCardReader, RoutedCardReader
from infrastructure.read_model.routing import (
    CardShardRouter,
    CatalogFallbackCapacityExceeded,
    CatalogShardUnassigned,
)

_MAX_MONEY = 9_007_199_254_740_991
_CARD_SORTS = {
    wire.CATALOG_SORT_UNSPECIFIED: CardSort.NEWEST,
    wire.CATALOG_SORT_NEWEST: CardSort.NEWEST,
    wire.CATALOG_SORT_PRICE_ASC: CardSort.PRICE_ASC,
    wire.CATALOG_SORT_PRICE_DESC: CardSort.PRICE_DESC,
    wire.CATALOG_SORT_POPULAR: CardSort.POPULAR,
}
_SEARCH_SORTS = {
    wire.SEARCH_SORT_UNSPECIFIED: ProductSortOption.RELEVANCE,
    wire.SEARCH_SORT_RELEVANCE: ProductSortOption.RELEVANCE,
    wire.SEARCH_SORT_NEWEST: ProductSortOption.NEWEST,
    wire.SEARCH_SORT_PRICE_ASC: ProductSortOption.PRICE_ASC,
    wire.SEARCH_SORT_PRICE_DESC: ProductSortOption.PRICE_DESC,
}


async def _abort(
    context: grpc.aio.ServicerContext, status: grpc.StatusCode, code: str
) -> NoReturn:
    await context.abort(status, code)
    raise AssertionError("gRPC abort returned")


def _product_id(value: str) -> uuid.UUID:
    product_id = uuid.UUID(value)
    if not product_id.int:
        raise ValueError("invalid_product_id")
    return product_id


def _filters(
    request: wire.ListProductCardsRequest | wire.SearchProductsRequest,
) -> tuple[int, str | None, float | None, float | None]:
    limit = request.limit if request.HasField("limit") else 20
    if not 1 <= limit <= 50:
        raise ValueError("invalid_limit")
    category = request.category if request.HasField("category") else None
    low = request.min_price_minor if request.HasField("min_price_minor") else None
    high = request.max_price_minor if request.HasField("max_price_minor") else None
    if any(value is not None and not 0 <= value <= _MAX_MONEY for value in (low, high)):
        raise ValueError("invalid_price_range")
    if low is not None and high is not None and low > high:
        raise ValueError("invalid_price_range")
    return (
        limit,
        category,
        None if low is None else low / 100,
        None if high is None else high / 100,
    )


def _summary(view: ProductView) -> wire.ProductSummary:
    amount = rubles_to_kopecks(view.price)
    if not 0 <= amount <= _MAX_MONEY:
        raise ValueError("price_out_of_range")
    result = wire.ProductSummary(
        product_id=str(view.id),
        name=view.name,
        category=view.category,
        price=Money(amount_minor=amount, currency="RUB"),
    )
    if view.image_url is not None:
        result.image_url = view.image_url
    return result


class CatalogReadService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        storage: ProductImageUrlBuilder,
        bucket_name: str,
        search: ProductSearchPort,
        service_token: str,
        *,
        tenant_required: bool = False,
        card_sessions: async_sessionmaker[AsyncSession] | None = None,
        card_router: CardShardRouter | None = None,
        card_cache: CardCache | None = None,
    ) -> None:
        self._sessions = sessions
        self._card_sessions = card_sessions
        self._card_router = card_router
        self._card_cache = card_cache
        self._tenant_required = tenant_required
        self._storage = storage
        self._bucket_name = bucket_name
        self._search = search
        self._token = service_token.encode()

    async def _authorize(self, context: grpc.aio.ServicerContext) -> uuid.UUID | None:
        tenant = None
        if self._tenant_required or (
            self._card_router is not None and self._card_router.sharding_enabled
        ):
            tenant_headers = [
                value
                for key, value in context.invocation_metadata()
                if key == CATALOG_TENANT_HEADER
            ]
            if self._tenant_required or tenant_headers:
                try:
                    tenant = parse_catalog_tenant(tenant_headers)
                except ValueError:
                    await _abort(
                        context,
                        grpc.StatusCode.INVALID_ARGUMENT,
                        "invalid_catalog_tenant",
                    )
        values = [
            value.encode()
            for key, value in context.invocation_metadata()
            if key == "authorization" and isinstance(value, str)
        ]
        if (
            not self._token
            or len(values) != 1
            or not hmac.compare_digest(values[0], b"Bearer " + self._token)
        ):
            await _abort(
                context, grpc.StatusCode.UNAUTHENTICATED, "service_auth_required"
            )

        return tenant

    @asynccontextmanager
    async def _cards(
        self,
        tenant: uuid.UUID | None,
        context: grpc.aio.ServicerContext,
        *,
        cacheable: bool = False,
    ) -> AsyncIterator[CardReader]:
        with bind_catalog_tenant(tenant):
            if self._card_router is not None:
                try:
                    self._card_router.ensure_assignment(tenant)
                    reader: CardReader = RoutedCardReader(self._card_router, tenant)
                    if cacheable and self._card_cache is not None:
                        reader = self._card_cache.reader(reader, tenant)
                    yield reader
                except CatalogShardUnassigned:
                    await _abort(
                        context,
                        grpc.StatusCode.INVALID_ARGUMENT,
                        "catalog_tenant_shard_unassigned",
                    )
                except CatalogFallbackCapacityExceeded, CardSourceCapacityExceeded:
                    await _abort(
                        context,
                        grpc.StatusCode.UNAVAILABLE,
                        "catalog_capacity_exceeded",
                    )
            else:
                pool = self._card_sessions or self._sessions
                async with pool() as session:
                    yield (
                        PublicCardRepository(session)
                        if self._card_sessions is None
                        else PostgresCardReader(session)
                    )

    async def _with_images(self, cards: list[PublicCard]) -> list[ProductView]:
        return [
            card.product
            if card.image_s3_key is None
            else replace(
                card.product,
                image_url=await self._storage.build_presigned_url(
                    self._bucket_name, card.image_s3_key
                ),
            )
            for card in cards
        ]

    async def ListProductCards(
        self, request: wire.ListProductCardsRequest, context: grpc.aio.ServicerContext
    ) -> wire.ListProductCardsResponse:
        tenant = await self._authorize(context)
        try:
            limit, category, low, high = _filters(request)
            sort = _CARD_SORTS.get(request.sort)
            if sort is None:
                raise ValueError("invalid_sort")
            after = (
                decode_cursor(request.after, sort)
                if request.HasField("after")
                else None
            )
        except ValueError as exc:
            await _abort(context, grpc.StatusCode.INVALID_ARGUMENT, str(exc))

        async with self._cards(tenant, context, cacheable=True) as reader:
            page = await reader.list(
                CardQuery(
                    limit, sort, category, low, high, request.only_in_stock, after
                )
            )
            products = await self._with_images(page.items)
        reply = wire.ListProductCardsResponse(
            items=[
                wire.CatalogItem(product=_summary(product), in_stock=item.in_stock)
                for product, item in zip(products, page.items, strict=True)
            ]
        )
        if page.next_cursor is not None:
            reply.next_cursor = page.next_cursor
        return reply

    async def GetProductCard(
        self, request: wire.GetProductCardRequest, context: grpc.aio.ServicerContext
    ) -> wire.ProductCard:
        tenant = await self._authorize(context)
        try:
            product_id = _product_id(request.product_id)
        except ValueError:
            await _abort(
                context, grpc.StatusCode.INVALID_ARGUMENT, "invalid_product_id"
            )
        async with self._cards(tenant, context, cacheable=True) as reader:
            card = (await reader.get_by_ids([product_id])).get(product_id)
            if card is None:
                await _abort(context, grpc.StatusCode.NOT_FOUND, "product_not_found")
            (product,) = await self._with_images([card])
        return wire.ProductCard(
            item=wire.CatalogItem(product=_summary(product), in_stock=card.in_stock),
            description=product.description,
        )

    async def BatchGetCartProducts(
        self,
        request: wire.BatchGetCartProductsRequest,
        context: grpc.aio.ServicerContext,
    ) -> wire.BatchGetCartProductsResponse:
        tenant = await self._authorize(context)
        try:
            ids = [_product_id(raw) for raw in request.product_ids]
            if not 1 <= len(ids) <= 100 or len(set(ids)) != len(ids):
                raise ValueError
        except ValueError:
            await _abort(
                context, grpc.StatusCode.INVALID_ARGUMENT, "invalid_product_ids"
            )
        async with self._cards(tenant, context) as reader:
            cards = await reader.get_by_ids(ids)
            products = await self._with_images([cards[k] for k in ids if k in cards])
        items = []
        for product in products:
            item = wire.CartProductSummary(
                product_id=str(product.id), name=product.name
            )
            if product.image_url is not None:
                item.image_url = product.image_url
            items.append(item)
        return wire.BatchGetCartProductsResponse(items=items)

    async def SearchProducts(
        self, request: wire.SearchProductsRequest, context: grpc.aio.ServicerContext
    ) -> wire.SearchProductsResponse:
        tenant = await self._authorize(context)
        try:
            limit, category, low, high = _filters(request)
            text = request.query.strip()
            if not 1 <= len(text) <= 128:
                raise ValueError("invalid_query")
            sort = _SEARCH_SORTS.get(request.sort)
            if sort is None:
                raise ValueError("invalid_sort")
            cursor = (
                decode_search_cursor(request.after, expected_sort=sort)
                if request.HasField("after")
                else None
            )
        except ValueError as exc:
            await _abort(context, grpc.StatusCode.INVALID_ARGUMENT, str(exc))
        with bind_catalog_tenant(tenant):
            page = await self._search.search(
                text,
                category=category,
                min_price=low,
                max_price=high,
                sort=sort,
                limit=limit,
                cursor=cursor,
            )
        # Only the PostgreSQL lookup occupies a primary fallback slot.
        async with self._cards(tenant, context) as reader:
            visible = await reader.get_by_ids([view.id for view in page.items])
        products = await self._with_images(
            [visible[view.id] for view in page.items if view.id in visible],
        )
        reply = wire.SearchProductsResponse(
            items=[_summary(product) for product in products]
        )
        if page.page_info.next_cursor is not None:
            reply.next_cursor = page.page_info.next_cursor
        return reply
