import uuid
from typing import Annotated

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, status
from kernel_domain.result import Result
from kernel_platform.http.envelope import ApiResponse
from kernel_platform.http.match import match_result
from kernel_platform.security import Actor, ActorRole

from contracts.order import OrderView
from core.application.commands import CancelOrderCommand, CancelOrderCommandHandler
from core.application.queries import GetOrderQuery, GetOrderQueryHandler
from core.container import Container
from hosts.http_api.auth import AuthContext, AuthDependency


def build_router(authenticate: AuthDependency) -> APIRouter:
    router = APIRouter(prefix="/api/v1/orders", tags=["orders"])

    @router.get("/{order_id}", response_model=ApiResponse[OrderView])
    @inject
    async def get_order(
        order_id: uuid.UUID,
        auth: Annotated[AuthContext, Depends(authenticate)],
        handler: Annotated[GetOrderQueryHandler, Depends(Provide[Container.get_order])],
    ) -> ApiResponse[OrderView]:
        query = GetOrderQuery(order_id=order_id, user_id=auth.user_id, role=auth.role)
        result: Result[OrderView] = await handler.execute(query)
        return match_result(result)

    @router.post(
        "/{order_id}/cancel",
        response_model=ApiResponse[OrderView],
        status_code=status.HTTP_200_OK,
    )
    @inject
    async def cancel_order(
        order_id: uuid.UUID,
        auth: Annotated[AuthContext, Depends(authenticate)],
        handler: Annotated[
            CancelOrderCommandHandler, Depends(Provide[Container.cancel_order])
        ],
    ) -> ApiResponse[OrderView]:
        # issue #377, D6: как checkout — JWT + синхронная сверка активности
        # пользователя (fail-closed 503 при недоступном identity, ADR 0016).
        command = CancelOrderCommand(actor=_actor(auth), order_id=order_id)
        result: Result[OrderView] = await handler.execute(command)
        return match_result(result)

    def _actor(auth: AuthContext) -> Actor:
        return Actor(id=auth.user_id, role=ActorRole.USER)

    return router
