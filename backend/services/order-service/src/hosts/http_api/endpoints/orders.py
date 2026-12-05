import uuid

from fastapi import APIRouter, status
from kernel_domain.result import Result
from kernel_platform.http.envelope import ApiResponse
from kernel_platform.http.match import match_result
from kernel_platform.security import Actor, ActorRole

from contracts.order import OrderView
from core.application.commands import CancelOrderCommand
from core.application.queries import GetOrderQuery
from hosts.http_api.auth import RequiredActiveUser
from hosts.http_api.dependencies import CancelOrderDI, GetOrderDI

router = APIRouter(prefix="/api/v1/orders", tags=["orders"])


@router.get("/{order_id}", response_model=ApiResponse[OrderView])
async def get_order(
    order_id: uuid.UUID, auth: RequiredActiveUser, handler: GetOrderDI
) -> ApiResponse[OrderView]:
    query = GetOrderQuery(order_id=order_id, user_id=auth.user_id, role=auth.role)
    result: Result[OrderView] = await handler.execute(query)
    return match_result(result)


@router.post(
    "/{order_id}/cancel",
    response_model=ApiResponse[OrderView],
    status_code=status.HTTP_200_OK,
)
async def cancel_order(
    order_id: uuid.UUID, auth: RequiredActiveUser, handler: CancelOrderDI
) -> ApiResponse[OrderView]:
    # issue #377, D6: как checkout — JWT + синхронная сверка активности
    # пользователя (fail-closed 503 при недоступном identity, ADR 0016).
    command = CancelOrderCommand(actor=_actor(auth), order_id=order_id)
    result: Result[OrderView] = await handler.execute(command)
    return match_result(result)


def _actor(auth: RequiredActiveUser) -> Actor:
    return Actor(id=auth.user_id, role=ActorRole.USER)
