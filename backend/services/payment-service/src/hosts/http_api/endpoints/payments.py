from typing import Annotated

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Header, status
from kernel_domain.result import Result
from kernel_platform.http.envelope import ApiResponse
from kernel_platform.http.match import match_created, match_result
from kernel_platform.security import Actor, ActorRole

from contracts.payment import PaymentAuthorizationView
from core.application.commands import (
    AuthorizePaymentCommand,
    AuthorizePaymentCommandHandler,
    CapturePaymentCommand,
    CapturePaymentCommandHandler,
    VoidPaymentCommand,
    VoidPaymentCommandHandler,
)
from core.application.queries import LookupPaymentQuery, LookupPaymentQueryHandler
from core.container import Container
from hosts.http_api.auth import AuthContext, AuthDependency
from hosts.http_api.schemas import (
    AuthorizePaymentRequest,
    CapturePaymentRequest,
    LookupPaymentRequest,
    VoidPaymentRequest,
)


def build_router(authenticate: AuthDependency) -> APIRouter:
    router = APIRouter(prefix="/api/v1/payments", tags=["payments"])

    IdempotencyKeyHeader = Annotated[str, Header(alias="Idempotency-Key")]

    @router.post(
        "/authorizations",
        response_model=ApiResponse[PaymentAuthorizationView],
        status_code=status.HTTP_201_CREATED,
    )
    @inject
    async def authorize_payment(
        request: AuthorizePaymentRequest,
        idempotency_key: IdempotencyKeyHeader,
        auth: Annotated[AuthContext, Depends(authenticate)],
        handler: Annotated[
            AuthorizePaymentCommandHandler, Depends(Provide[Container.authorize])
        ],
    ) -> ApiResponse[PaymentAuthorizationView]:
        command: AuthorizePaymentCommand = request.to_command(
            idempotency_key=idempotency_key, actor=_actor(auth)
        )
        result: Result[PaymentAuthorizationView] = await handler.execute(command)
        return match_created(result)

    @router.post(
        "/authorizations/{authorization_id}/void",
        response_model=ApiResponse[PaymentAuthorizationView],
        status_code=status.HTTP_200_OK,
    )
    @inject
    async def void_payment(
        request: Annotated[VoidPaymentRequest, Depends()],
        auth: Annotated[AuthContext, Depends(authenticate)],
        handler: Annotated[VoidPaymentCommandHandler, Depends(Provide[Container.void])],
    ) -> ApiResponse[PaymentAuthorizationView]:
        command: VoidPaymentCommand = request.to_command(actor=_actor(auth))
        result: Result[PaymentAuthorizationView] = await handler.execute(command)
        return match_result(result)

    @router.post(
        "/authorizations/{authorization_id}/capture",
        response_model=ApiResponse[PaymentAuthorizationView],
        status_code=status.HTTP_200_OK,
    )
    @inject
    async def capture_payment(
        request: Annotated[CapturePaymentRequest, Depends()],
        auth: Annotated[AuthContext, Depends(authenticate)],
        handler: Annotated[
            CapturePaymentCommandHandler, Depends(Provide[Container.capture])
        ],
    ) -> ApiResponse[PaymentAuthorizationView]:
        command: CapturePaymentCommand = request.to_command(actor=_actor(auth))
        result: Result[PaymentAuthorizationView] = await handler.execute(command)
        return match_result(result)

    @router.get(
        "/lookup/{idempotency_key}",
        response_model=ApiResponse[PaymentAuthorizationView],
        status_code=status.HTTP_200_OK,
    )
    @inject
    async def lookup_payment(
        request: Annotated[LookupPaymentRequest, Depends()],
        auth: Annotated[AuthContext, Depends(authenticate)],
        handler: Annotated[
            LookupPaymentQueryHandler, Depends(Provide[Container.lookup])
        ],
    ) -> ApiResponse[PaymentAuthorizationView]:
        query: LookupPaymentQuery = request.to_query(actor=_actor(auth))
        result: Result[PaymentAuthorizationView] = await handler.execute(query)
        return match_result(result)

    def _actor(auth: AuthContext) -> Actor:
        return Actor(id=auth.user_id, role=ActorRole.USER)

    return router
