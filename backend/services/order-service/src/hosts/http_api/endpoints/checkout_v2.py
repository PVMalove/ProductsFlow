from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Response
from fastapi.openapi.utils import get_openapi
from kernel_platform.http.errors import ApiError
from kernel_platform.http.match import unwrap_result
from kernel_platform.http.problem_details import ProblemRoute
from kernel_platform.security import Actor, ActorRole
from pydantic import BaseModel, PositiveInt

from contracts.order import OrderView
from core.application.commands import CheckoutCommand, RemoveCartLineCommand
from core.application.commands.checkout import quote_lines
from core.application.commands.confirmed_checkout import (
    CheckoutConfirmation,
    ConfirmedCheckoutHandler,
    cart_error,
    total_minor,
)
from core.application.errors import ApplicationError, CatalogUnavailableError
from core.application.queries import GetOrderQuery
from core.application.views import order_view
from core.domain.errors import OrderErrors
from hosts.http_api.auth import RequiredActiveUser
from hosts.http_api.dependencies import (
    CartRepositoryDI,
    CatalogClientDI,
    CheckoutUnitOfWorkDI,
    GetOrderDI,
    RemoveCartLineDI,
)
from infrastructure.clock import utc_now
from settings import settings

router = APIRouter(prefix="/api/v2", route_class=ProblemRoute)
schema = APIRouter()
IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]


class Money(BaseModel):
    amount_minor: PositiveInt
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


@router.get("/cart")
async def read_cart(
    auth: RequiredActiveUser, repository: CartRepositoryDI, response: Response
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
async def remove_line(
    line_id: UUID, auth: RequiredActiveUser, handler: RemoveCartLineDI
) -> Response:
    if not line_id.int:
        raise _invalid_uuid()
    try:
        unwrap_result(
            await handler.execute(
                RemoveCartLineCommand(
                    actor=Actor(id=auth.user_id, role=ActorRole.USER), line_id=line_id
                )
            )
        )
    except ApplicationError as error:
        raise _to_api_error(error) from error
    return Response(status_code=204)


@router.get("/orders/checkout-quote")
async def read_quote(
    cart_version: UUID,
    auth: RequiredActiveUser,
    uow: CheckoutUnitOfWorkDI,
    catalog: CatalogClientDI,
    response: Response,
) -> Quote:
    if not cart_version.int:
        raise _invalid_uuid()
    async with uow:
        cart = await uow.carts.get_for_user(auth.user_id)
        error = cart_error(cart, cart_version)
        if error:
            raise ApiError(status_code=409, code=error.code, message=error.description)
    assert cart is not None
    try:
        amount = total_minor(await quote_lines(catalog, cart, auth.token))
    except CatalogUnavailableError as unavailable:
        raise _to_api_error(unavailable) from unavailable
    if amount <= 0:
        raise ApiError(
            status_code=422,
            code="invalid_checkout_total",
            message="Сумма заказа должна быть положительной",
        )
    response.headers["Cache-Control"] = "no-store"
    return Quote(
        cart_version=cart_version, total=Money(amount_minor=amount, currency="RUB")
    )


@router.post("/orders", status_code=201, responses={200: {"model": OrderView}})
async def checkout_confirmed(
    body: CheckoutBody,
    idempotency_key: IdempotencyKey,
    auth: RequiredActiveUser,
    uow: CheckoutUnitOfWorkDI,
    catalog: CatalogClientDI,
    response: Response,
) -> OrderView:
    if settings.app_env.lower() not in {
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
        execution = unwrap_result(
            await ConfirmedCheckoutHandler(uow, catalog, utc_now).execute(
                command, confirmation
            )
        )
    except CatalogUnavailableError as unavailable:
        raise _to_api_error(unavailable) from unavailable
    if execution.replayed:
        response.status_code = 200
    else:
        response.headers["Location"] = f"/api/v2/orders/{execution.order.id}"
    response.headers["Cache-Control"] = "no-store"
    return execution.order


@router.get("/orders/checkout-result")
async def recover_checkout(
    idempotency_key: IdempotencyKey,
    auth: RequiredActiveUser,
    uow: CheckoutUnitOfWorkDI,
    response: Response,
) -> OrderView:
    if not idempotency_key.int:
        raise _invalid_uuid()
    async with uow:
        record = await uow.idempotency_keys.get(auth.user_id, str(idempotency_key))
        if record is not None and record.request_fingerprint.startswith("v2:"):
            order = await uow.orders.get_by_id(record.order_id)
            if order is not None and order.user_id == auth.user_id:
                response.headers["Cache-Control"] = "no-store"
                return order_view(order)
    error = OrderErrors.order_not_found()
    raise ApiError(status_code=404, code=error.code, message=error.description)


@router.get("/orders/{order_id}")
async def read_order(
    order_id: UUID, auth: RequiredActiveUser, handler: GetOrderDI, response: Response
) -> OrderView:
    if not order_id.int:
        raise _invalid_uuid()
    response.headers["Cache-Control"] = "no-store"
    return unwrap_result(await handler.execute(GetOrderQuery(order_id, auth.user_id)))


@schema.get("/api/v2/order/openapi.json", include_in_schema=False)
async def openapi_v2() -> dict[str, Any]:
    return get_openapi(
        title="ProductsFlow Order API", version="2", routes=router.routes
    )
