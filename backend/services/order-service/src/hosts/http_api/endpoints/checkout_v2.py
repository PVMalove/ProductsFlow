from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Header, Response
from fastapi.openapi.utils import get_openapi
from kernel_platform.http.errors import ApiError
from kernel_platform.http.match import unwrap_result
from kernel_platform.http.problem_details import ProblemRoute
from kernel_platform.security import Actor, ActorRole
from pydantic import BaseModel, Field

from contracts.order import OrderView
from core.application.checkout_quote import MAX_TOTAL_MINOR
from core.application.commands import (
    CheckoutCommand,
    RemoveCartLineCommand,
    RemoveCartLineCommandHandler,
)
from core.application.commands.confirmed_checkout import (
    CheckoutConfirmation,
    ConfirmedCheckoutHandler,
)
from core.application.errors import ApplicationError, CatalogUnavailableError
from core.application.ports import CatalogQuotePort
from core.application.queries import GetOrderQuery, GetOrderQueryHandler
from core.application.queries.confirmed_checkout import checkout_quote, checkout_result
from core.container import Container
from core.domain.repositories import CartRepository
from core.domain.unit_of_work import CheckoutUnitOfWork
from hosts.http_api.auth import AuthContext, AuthDependency


class Money(BaseModel):
    amount_minor: Annotated[int, Field(gt=0, le=MAX_TOTAL_MINOR)]
    currency: Literal["RUB"]


class CheckoutBody(BaseModel):
    cart_version: UUID
    expected_total: Money
    payment_method_token: Literal["success", "decline", "timeout", "unknown_capture"]


@dataclass(frozen=True)
class CartLine:
    line_id: UUID
    product_id: UUID
    quantity: int
    locked: bool
    unavailable_reason: str | None


@dataclass(frozen=True)
class CartSnapshot:
    cart_id: UUID | None
    cart_version: UUID | None
    has_locked_lines: bool
    lines: list[CartLine]


class Quote(BaseModel):
    cart_version: UUID
    total: Money


def _invalid_uuid() -> ApiError:
    return ApiError(
        status_code=422, code="invalid_uuid", message="Требуется непустой UUID"
    )


def _to_api_error(error: ApplicationError) -> ApiError:
    return ApiError(
        status_code=error.status_code, code=error.code, message=error.message
    )


def build_router(authenticate: AuthDependency) -> tuple[APIRouter, APIRouter]:
    router = APIRouter(prefix="/api/v2", route_class=ProblemRoute)
    schema = APIRouter()
    IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]

    @router.get("/cart")
    @inject
    async def read_cart(
        auth: Annotated[AuthContext, Depends(authenticate)],
        repository: Annotated[
            CartRepository, Depends(Provide[Container.cart_repository])
        ],
        response: Response,
    ) -> CartSnapshot:
        response.headers["Cache-Control"] = "no-store"
        cart = await repository.get_for_user(auth.user_id)
        if cart is None:
            return CartSnapshot(None, None, False, [])
        return CartSnapshot(
            cart.id.value,
            cart.version,
            cart.has_locked_lines(),
            [
                CartLine(
                    line.id,
                    line.product_id,
                    line.quantity,
                    line.locked_by_order_id is not None,
                    line.unavailable_reason,
                )
                for line in cart.lines
            ],
        )

    @router.delete("/cart/lines/{line_id}", status_code=204)
    @inject
    async def remove_line(
        line_id: UUID,
        auth: Annotated[AuthContext, Depends(authenticate)],
        handler: Annotated[
            RemoveCartLineCommandHandler, Depends(Provide[Container.remove_cart_line])
        ],
    ) -> Response:
        if not line_id.int:
            raise _invalid_uuid()
        try:
            unwrap_result(
                await handler.execute(
                    RemoveCartLineCommand(
                        actor=Actor(id=auth.user_id, role=ActorRole.USER),
                        line_id=line_id,
                    )
                )
            )
        except ApplicationError as error:
            raise _to_api_error(error) from error
        return Response(status_code=204)

    @router.get("/orders/checkout-quote")
    @inject
    async def read_quote(
        cart_version: UUID,
        auth: Annotated[AuthContext, Depends(authenticate)],
        uow: Annotated[CheckoutUnitOfWork, Depends(Provide[Container.uow])],
        catalog: Annotated[CatalogQuotePort, Depends(Provide[Container.catalog])],
        response: Response,
    ) -> Quote:
        if not cart_version.int:
            raise _invalid_uuid()
        try:
            amount = unwrap_result(
                await checkout_quote(
                    uow,
                    catalog,
                    user_id=auth.user_id,
                    version=cart_version,
                    bearer_token=auth.token,
                )
            )
        except CatalogUnavailableError as unavailable:
            raise _to_api_error(unavailable) from unavailable
        response.headers["Cache-Control"] = "no-store"
        return Quote(
            cart_version=cart_version, total=Money(amount_minor=amount, currency="RUB")
        )

    @router.post("/orders", status_code=201, responses={200: {"model": OrderView}})
    @inject
    async def checkout_confirmed(
        body: CheckoutBody,
        idempotency_key: IdempotencyKey,
        auth: Annotated[AuthContext, Depends(authenticate)],
        handler: Annotated[
            ConfirmedCheckoutHandler, Depends(Provide[Container.confirmed_checkout])
        ],
        environment: Annotated[str, Depends(Provide[Container.config.app_env])],
        response: Response,
    ) -> OrderView:
        if environment.lower() not in {
            "dev",
            "development",
            "test",
            "testing",
            "local",
            "e2e",
        }:
            raise ApiError(
                status_code=503,
                code="checkout_provider_unavailable",
                message="Платёжный провайдер для оформления заказа не настроен",
            )
        if not idempotency_key.int or not body.cart_version.int:
            raise _invalid_uuid()
        command = CheckoutCommand(
            Actor(id=auth.user_id, role=ActorRole.USER),
            str(idempotency_key),
            auth.token,
        )
        confirmation = CheckoutConfirmation(
            body.cart_version,
            body.expected_total.amount_minor,
            body.payment_method_token,
        )
        try:
            execution = unwrap_result(await handler.execute(command, confirmation))
        except CatalogUnavailableError as unavailable:
            raise _to_api_error(unavailable) from unavailable
        if execution.replayed:
            response.status_code = 200
        else:
            response.headers["Location"] = f"/api/v2/orders/{execution.order.id}"
        response.headers["Cache-Control"] = "no-store"
        return execution.order

    @router.get("/orders/checkout-result")
    @inject
    async def recover_checkout(
        idempotency_key: IdempotencyKey,
        auth: Annotated[AuthContext, Depends(authenticate)],
        uow: Annotated[CheckoutUnitOfWork, Depends(Provide[Container.uow])],
        response: Response,
    ) -> OrderView:
        if not idempotency_key.int:
            raise _invalid_uuid()
        response.headers["Cache-Control"] = "no-store"
        return unwrap_result(await checkout_result(uow, auth.user_id, idempotency_key))

    @router.get("/orders/{order_id}")
    @inject
    async def read_order(
        order_id: UUID,
        auth: Annotated[AuthContext, Depends(authenticate)],
        handler: Annotated[GetOrderQueryHandler, Depends(Provide[Container.get_order])],
        response: Response,
    ) -> OrderView:
        if not order_id.int:
            raise _invalid_uuid()
        response.headers["Cache-Control"] = "no-store"
        return unwrap_result(
            await handler.execute(GetOrderQuery(order_id, auth.user_id, auth.role))
        )

    @schema.get("/api/v2/order/openapi.json", include_in_schema=False)
    async def openapi_v2() -> dict[str, Any]:
        return get_openapi(
            title="ProductsFlow Order API", version="2", routes=router.routes
        )

    return router, schema
