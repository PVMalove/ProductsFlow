from typing import Annotated

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, status
from kernel_domain.result import Result
from kernel_platform.http.envelope import ApiResponse
from kernel_platform.http.match import match_created
from kernel_platform.security import Actor, ActorRole

from contracts.order import OrderView
from core.application.commands import CheckoutCommand, CheckoutCommandHandler
from core.container import Container
from hosts.http_api.auth import AuthContext, AuthDependency
from hosts.http_api.schemas import CheckoutRequest


def build_router(authenticate: AuthDependency) -> APIRouter:
    router = APIRouter(prefix="/api/v1/checkout", tags=["checkout"])

    @router.post(
        "", response_model=ApiResponse[OrderView], status_code=status.HTTP_201_CREATED
    )
    @inject
    async def checkout(
        request: Annotated[CheckoutRequest, Depends()],
        auth: Annotated[AuthContext, Depends(authenticate)],
        handler: Annotated[
            CheckoutCommandHandler, Depends(Provide[Container.checkout])
        ],
    ) -> ApiResponse[OrderView]:
        command: CheckoutCommand = request.to_command(
            actor=_actor(auth),
            bearer_token=auth.token,
        )
        result: Result[OrderView] = await handler.execute(command)
        return match_created(result)

    def _actor(auth: AuthContext) -> Actor:
        return Actor(id=auth.user_id, role=ActorRole.USER)

    return router
