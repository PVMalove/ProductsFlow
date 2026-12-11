import uuid
from typing import Annotated

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, status
from kernel_domain.result import Result
from kernel_platform.http.envelope import ApiResponse
from kernel_platform.http.match import match_created, match_result
from kernel_platform.security import Actor, ActorRole

from contracts.cart import CartLineView, CartView
from core.application.commands import (
    AddCartLineCommand,
    AddCartLineCommandHandler,
    RemoveCartLineCommand,
    RemoveCartLineCommandHandler,
    UpdateCartLineQuantityCommand,
    UpdateCartLineQuantityCommandHandler,
)
from core.application.queries import GetCartQuery, GetCartQueryHandler
from core.container import Container
from hosts.http_api.auth import AuthContext, AuthDependency
from hosts.http_api.schemas import (
    AddCartLineRequest,
    GetCartRequest,
    RemoveCartLineRequest,
    UpdateCartLineRequest,
)


def build_router(authenticate: AuthDependency) -> APIRouter:
    router = APIRouter(prefix="/api/v1/cart", tags=["cart"])

    @router.get(
        "", response_model=ApiResponse[CartView], status_code=status.HTTP_200_OK
    )
    @inject
    async def get_cart(
        request: Annotated[GetCartRequest, Depends()],
        auth: Annotated[AuthContext, Depends(authenticate)],
        handler: Annotated[GetCartQueryHandler, Depends(Provide[Container.get_cart])],
    ) -> ApiResponse[CartView]:
        query: GetCartQuery = request.to_query(actor=_actor(auth))
        result: Result[CartView] = await handler.execute(query)
        return match_result(result)

    @router.post(
        "/lines",
        response_model=ApiResponse[CartLineView],
        status_code=status.HTTP_201_CREATED,
    )
    @inject
    async def add_cart_line(
        request: AddCartLineRequest,
        auth: Annotated[AuthContext, Depends(authenticate)],
        handler: Annotated[
            AddCartLineCommandHandler, Depends(Provide[Container.add_cart_line])
        ],
    ) -> ApiResponse[CartLineView]:
        command: AddCartLineCommand = request.to_command(actor=_actor(auth))
        result: Result[CartLineView] = await handler.execute(command)
        return match_created(result)

    @router.patch(
        "/lines/{line_id}",
        response_model=ApiResponse[CartLineView],
        status_code=status.HTTP_200_OK,
    )
    @inject
    async def update_cart_line(
        line_id: uuid.UUID,
        request: UpdateCartLineRequest,
        auth: Annotated[AuthContext, Depends(authenticate)],
        handler: Annotated[
            UpdateCartLineQuantityCommandHandler,
            Depends(Provide[Container.update_cart_line]),
        ],
    ) -> ApiResponse[CartLineView]:
        command: UpdateCartLineQuantityCommand = request.to_command(
            line_id=line_id, actor=_actor(auth)
        )
        result: Result[CartLineView] = await handler.execute(command)
        return match_result(result)

    @router.delete(
        "/lines/{line_id}",
        response_model=ApiResponse[None],
        status_code=status.HTTP_200_OK,
    )
    @inject
    async def remove_cart_line(
        request: Annotated[RemoveCartLineRequest, Depends()],
        auth: Annotated[AuthContext, Depends(authenticate)],
        handler: Annotated[
            RemoveCartLineCommandHandler, Depends(Provide[Container.remove_cart_line])
        ],
    ) -> ApiResponse[None]:
        command: RemoveCartLineCommand = request.to_command(actor=_actor(auth))
        result: Result[None] = await handler.execute(command)
        return match_result(result)

    def _actor(auth: AuthContext) -> Actor:
        # order-service допускает любого аутентифицированного пользователя ко
        # всем операциям над СОБСТВЕННОЙ корзиной — роль не проверяется.
        return Actor(id=auth.user_id, role=ActorRole.USER)

    return router
