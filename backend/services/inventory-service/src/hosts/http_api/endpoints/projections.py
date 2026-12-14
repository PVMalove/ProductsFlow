from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from kernel_platform.http.envelope import ApiResponse
from kernel_platform.http.errors import ApiError
from observability.http_cache import apply_public_cache, compute_weak_etag

from contracts.inventory import ReservationProjectionView, StockProjectionView
from core.application.inventory_projection import InventoryProjectionReader
from core.container import Container
from hosts.http_api.auth import AuthContext
from infrastructure.metrics.cqrs import observe

_EPOCH = datetime(1, 1, 1, tzinfo=UTC)

ReaderDependency = Annotated[
    InventoryProjectionReader | None, Depends(Provide[Container.projection_reader])
]


def _require_reader(
    reader: InventoryProjectionReader | None,
) -> InventoryProjectionReader:
    if reader is None:
        raise ApiError(
            status_code=503,
            code="inventory_projection_unavailable",
            message="Хранилище проекций Inventory недоступно",
        )
    return reader


def build_router(
    auth: Callable[..., Awaitable[AuthContext]],
    *,
    strict_freshness: bool,
    budget_seconds: int,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/inventory", tags=["inventory"])

    def freshness(
        response: Response, document: StockProjectionView | ReservationProjectionView
    ) -> Response | None:
        age_ms = max(
            0, int((datetime.now(UTC) - document.updated_at_utc).total_seconds() * 1000)
        )
        response.headers["X-Inventory-Projection-Version"] = str(
            document.projection_version
        )
        response.headers["X-Inventory-Projection-Age-Ms"] = str(age_ms)
        if strict_freshness and age_ms > budget_seconds * 1000:
            return JSONResponse(
                {
                    "error": {
                        "code": "inventory_projection_stale",
                        "message": "Проекция Inventory устарела",
                    }
                },
                status_code=503,
                headers={**response.headers, "Retry-After": "2"},
            )
        return None

    @router.get("/{product_id}", response_model=ApiResponse[StockProjectionView])
    @inject
    async def stock(
        product_id: UUID, request: Request, response: Response, reader: ReaderDependency
    ) -> ApiResponse[StockProjectionView] | Response:
        view = await observe(
            "GetInventoryStockQuery",
            "query",
            _require_reader(reader).get_stock(product_id),
        )
        if view is None:
            raise ApiError(
                status_code=404, code="stock_not_found", message="Остаток не найден"
            )
        if stale := freshness(response, view):
            return stale
        delta = view.updated_at_utc - _EPOCH
        ticks = (
            (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
        ) * 10
        etag = compute_weak_etag(
            f"{product_id.hex}:{view.quantity}:{view.reserved}:{view.available}:"
            f"{view.projection_version}:{ticks}"
        )
        cached = apply_public_cache(
            request.headers,
            response,
            etag=etag,
            max_age_seconds=5,
            stale_while_revalidate_seconds=15,
        )
        if cached is not None:
            cached.headers.update(response.headers)
            return cached
        return ApiResponse(data=view)

    @router.get(
        "/reservations/{order_id}",
        response_model=ApiResponse[ReservationProjectionView],
        dependencies=[Depends(auth)],
    )
    @inject
    async def reservation(
        order_id: UUID, response: Response, reader: ReaderDependency
    ) -> ApiResponse[ReservationProjectionView] | Response:
        view = await observe(
            "GetReservationByOrderQuery",
            "query",
            _require_reader(reader).get_reservation(order_id),
        )
        if view is None:
            raise ApiError(
                status_code=404,
                code="reservation_not_found",
                message="Резерв не найден",
            )
        if stale := freshness(response, view):
            return stale
        return ApiResponse(data=view)

    return router
