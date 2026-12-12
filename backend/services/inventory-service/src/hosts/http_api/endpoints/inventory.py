import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, status
from kernel_domain.result import Result
from kernel_platform.http.envelope import ApiResponse
from kernel_platform.http.match import match_result
from kernel_platform.security import Actor

from contracts.inventory import InventoryView
from core.application.commands import (
    AdjustInventoryStockCommand,
    AdjustInventoryStockCommandHandler,
)
from core.application.commands.initialize_inventory import (
    InitializeInventoryCommandHandler,
)
from core.container import Container
from hosts.http_api.auth import AdminDependency, AuthContext
from hosts.http_api.schemas import InventoryAdjustmentRequest


def build_router(
    admin: AdminDependency, auth: Callable[..., Awaitable[AuthContext]]
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/inventory", tags=["inventory"])

    @router.post(
        "/{product_id}/initialize",
        dependencies=[Depends(auth)],
        response_model=ApiResponse[InventoryView],
        status_code=status.HTTP_201_CREATED,
    )
    @inject
    async def initialize_inventory_stock(
        product_id: uuid.UUID,
        handler: Annotated[
            InitializeInventoryCommandHandler,
            Depends(Provide[Container.initialize_stock]),
        ],
    ) -> ApiResponse[InventoryView]:
        return match_result(await handler.execute(product_id))

    @router.post(
        "/{product_id}/adjustments",
        response_model=ApiResponse[InventoryView],
        status_code=status.HTTP_200_OK,
    )
    @inject
    async def adjust_inventory_stock(
        product_id: uuid.UUID,
        request: InventoryAdjustmentRequest,
        actor: Annotated[Actor, Depends(admin)],
        handler: Annotated[
            AdjustInventoryStockCommandHandler, Depends(Provide[Container.adjust_stock])
        ],
    ) -> ApiResponse[InventoryView]:
        command: AdjustInventoryStockCommand = request.to_command(
            product_id=product_id, actor=actor
        )
        result: Result[InventoryView] = await handler.execute(command)
        return match_result(result)

    return router
