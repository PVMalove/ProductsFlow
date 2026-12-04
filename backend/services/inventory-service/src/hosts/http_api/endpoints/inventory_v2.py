import hashlib
from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.openapi.utils import get_openapi
from kernel_platform.http.errors import ApiError
from kernel_platform.http.match import unwrap_result
from kernel_platform.http.problem_details import ProblemRoute

from contracts.inventory import InventoryView, StockView
from hosts.http_api.auth import AdminActor
from hosts.http_api.dependencies import AdjustInventoryStockDI, GetStockDI
from hosts.http_api.schemas import InventoryAdjustmentRequest

router = APIRouter(
    prefix="/api/v2/inventory", tags=["inventory"], route_class=ProblemRoute
)
schema = APIRouter()


@router.get(
    "/{product_id}",
    response_model=StockView,
    responses={304: {"description": "Not Modified"}},
)
async def stock(
    product_id: UUID, request: Request, response: Response, handler: GetStockDI
) -> StockView | Response:
    view = await handler.execute(product_id)
    if view is None:
        raise ApiError(
            status_code=404, code="stock_not_found", message="Остаток не найден"
        )
    fingerprint = f"{product_id}:{view.quantity}:{view.reserved}".encode()
    etag = f'"{hashlib.sha256(fingerprint).hexdigest()}"'
    headers = {"ETag": etag, "Cache-Control": "public, max-age=5"}
    validators = request.headers.getlist("if-none-match")
    if any(
        candidate.strip().removeprefix("W/") in {etag, "*"}
        for header in validators
        for candidate in header.split(",")
    ):
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return view


@router.post("/{product_id}/adjustments")
async def adjust_stock(
    product_id: UUID,
    request: InventoryAdjustmentRequest,
    actor: AdminActor,
    handler: AdjustInventoryStockDI,
) -> InventoryView:
    return unwrap_result(
        await handler.execute(request.to_command(product_id=product_id, actor=actor))
    )


@schema.get("/api/v2/inventory/openapi.json", include_in_schema=False)
async def openapi_v2() -> dict:
    return get_openapi(
        title="ProductsFlow Inventory API", version="2", routes=router.routes
    )
