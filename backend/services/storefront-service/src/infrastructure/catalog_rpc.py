import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

import grpc
from contracts_grpc import catalog_read_pb2 as wire
from contracts_grpc import catalog_read_pb2_grpc as services

from contracts.catalog import CatalogItem, Money, ProductDetails, ProductSummary
from core.application.catalog import (
    CatalogFailure,
    CatalogFilters,
    CatalogSort,
    Page,
    SearchSort,
)
from infrastructure.grpc_resilience import GrpcCallExecutor, GrpcCircuitOpen
from infrastructure.settings import Settings

_FAILURES = {
    grpc.StatusCode.INVALID_ARGUMENT: ("invalid_request", 400),
    grpc.StatusCode.NOT_FOUND: ("product_not_found", 404),
    grpc.StatusCode.RESOURCE_EXHAUSTED: ("catalog_overloaded", 503),
    grpc.StatusCode.UNAVAILABLE: ("catalog_unavailable", 503),
    grpc.StatusCode.DEADLINE_EXCEEDED: ("catalog_timeout", 504),
}


def open_channel(target: str, ca_file: str, *, production: bool) -> grpc.aio.Channel:
    options = (("grpc.enable_retries", 0),)
    if production or ca_file:
        roots = Path(ca_file).read_bytes() if ca_file else None
        return grpc.aio.secure_channel(
            target, grpc.ssl_channel_credentials(roots), options=options
        )
    return grpc.aio.insecure_channel(target, options=options)


def _summary(product: wire.ProductSummary) -> ProductSummary:
    try:
        if (
            not product.price.HasField("amount_minor")
            or product.price.currency != "RUB"
        ):
            raise ValueError
        return ProductSummary(
            product_id=uuid.UUID(product.product_id),
            name=product.name,
            category=product.category,
            price=Money(amount_minor=product.price.amount_minor, currency="RUB"),
            image_url=product.image_url if product.HasField("image_url") else None,
        )
    except ValueError as exc:
        raise CatalogFailure("catalog_invalid_response", 502) from exc


class GrpcCatalogGateway:
    def __init__(
        self,
        channel: grpc.aio.Channel,
        token: str,
        timeout: float,
        *,
        search_timeout: float | None = None,
        executor: GrpcCallExecutor | None = None,
    ) -> None:
        self._stub = services.CatalogReadServiceStub(channel)
        self._metadata = (("authorization", f"Bearer {token}"),)
        self._timeout = timeout
        self._search_timeout = search_timeout if search_timeout is not None else timeout
        self._executor = executor or GrpcCallExecutor.configured("catalog", Settings())

    async def _call[T](
        self, call: Callable[..., Awaitable[T]], request: object, *, timeout: float
    ) -> T:
        try:
            return await self._executor.execute(
                call, request, metadata=self._metadata, timeout=timeout, retry_read=True
            )
        except GrpcCircuitOpen:
            raise CatalogFailure("catalog_unavailable", 503) from None
        except grpc.aio.AioRpcError as exc:
            code, status = _FAILURES.get(exc.code(), ("catalog_bad_gateway", 502))
            raise CatalogFailure(code, status) from exc

    async def list_products(
        self, filters: CatalogFilters, sort: CatalogSort, *, only_in_stock: bool
    ) -> Page[CatalogItem]:
        request = wire.ListProductCardsRequest(
            category=filters.category,
            min_price_minor=filters.min_price_minor,
            max_price_minor=filters.max_price_minor,
            limit=filters.limit,
            after=filters.after,
            sort=wire.CatalogSort.Value(f"CATALOG_SORT_{sort.upper()}"),
            only_in_stock=only_in_stock,
        )
        response: wire.ListProductCardsResponse = await self._call(
            self._stub.ListProductCards, request, timeout=self._timeout
        )
        return Page(
            [
                CatalogItem(
                    **_summary(item.product).model_dump(), in_stock=item.in_stock
                )
                for item in response.items
            ],
            response.next_cursor if response.HasField("next_cursor") else None,
        )

    async def get_product(self, product_id: uuid.UUID) -> ProductDetails:
        response: wire.ProductCard = await self._call(
            self._stub.GetProductCard,
            wire.GetProductCardRequest(product_id=str(product_id)),
            timeout=self._timeout,
        )
        product = _summary(response.item.product)
        if product.product_id != product_id:
            raise CatalogFailure("catalog_invalid_response", 502)
        return ProductDetails(
            **product.model_dump(),
            in_stock=response.item.in_stock,
            description=response.description,
        )

    async def search(
        self, query: str, filters: CatalogFilters, sort: SearchSort
    ) -> Page[ProductSummary]:
        request = wire.SearchProductsRequest(
            query=query,
            category=filters.category,
            min_price_minor=filters.min_price_minor,
            max_price_minor=filters.max_price_minor,
            limit=filters.limit,
            after=filters.after,
            sort=wire.SearchSort.Value(f"SEARCH_SORT_{sort.upper()}"),
        )
        response: wire.SearchProductsResponse = await self._call(
            self._stub.SearchProducts, request, timeout=self._search_timeout
        )
        return Page(
            [_summary(item) for item in response.items],
            response.next_cursor if response.HasField("next_cursor") else None,
        )
