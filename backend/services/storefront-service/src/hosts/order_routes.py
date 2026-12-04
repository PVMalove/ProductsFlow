from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from kernel_platform.http.envelope import ApiResponse
from pydantic import BaseModel, Field, SecretStr

from contracts.catalog import MAX_MONEY_MINOR, Money
from contracts.order import Cart, CheckoutQuote, Order
from core.application.order import CheckoutConfirmation, OrderFailure, OrderGateway
from hosts.web_auth import browser_session

router = APIRouter()
IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]


def is_web(request: Request) -> bool:
    return request.url.path.startswith("/api/web/v1/")


async def bearer_token(request: Request) -> str:
    if is_web(request):
        _, session = await browser_session(
            request, require_csrf=request.method in {"POST", "PUT", "PATCH", "DELETE"}
        )
        return session.access_token
    headers = request.headers.getlist("authorization")
    if len(headers) == 1:
        scheme, _, token = headers[0].partition(" ")
        if scheme.lower() == "bearer" and token and len(token) <= 8192:
            return token
    raise OrderFailure("invalid_token", 401)


def order_gateway(request: Request) -> OrderGateway:
    channel = "web_orders" if is_web(request) else "orders"
    gateway: OrderGateway | None = getattr(request.app.state, channel, None)
    if gateway is None:
        raise OrderFailure("order_unavailable", 503)
    return gateway


BuyerToken = Annotated[str, Depends(bearer_token)]
Orders = Annotated[OrderGateway, Depends(order_gateway)]


class LineQuantity(BaseModel):
    quantity: Annotated[int, Field(gt=0, le=2_147_483_647, strict=True)]


class NewLine(LineQuantity):
    product_id: UUID


class ExpectedTotal(BaseModel):
    amount_minor: Annotated[int, Field(gt=0, le=MAX_MONEY_MINOR, strict=True)]
    currency: Literal["RUB"]


class CheckoutBody(BaseModel):
    cart_version: UUID
    expected_total: ExpectedTotal
    payment_method_token: Annotated[SecretStr, Field(min_length=1, max_length=1024)]


def _id(value: UUID, name: str, *, body: bool = False) -> UUID:
    if not value.int:
        raise OrderFailure(
            "invalid_body" if body else f"invalid_{name}", 422 if body else 400
        )
    return value


def _private[T](response: Response, data: T) -> ApiResponse[T]:
    response.headers["Cache-Control"] = "no-store"
    return ApiResponse(data=data)


@router.get("/cart")
async def read_cart(
    token: BuyerToken, orders: Orders, response: Response
) -> ApiResponse[Cart]:
    return _private(response, await orders.get_cart(token))


@router.post("/cart/lines")
async def add_line(
    data: NewLine, token: BuyerToken, orders: Orders, response: Response
) -> ApiResponse[Cart]:
    cart = await orders.add_line(
        token, _id(data.product_id, "product_id", body=True), data.quantity
    )
    return _private(response, cart)


@router.put("/cart/lines/{line_id}")
async def update_line(
    line_id: UUID,
    data: LineQuantity,
    token: BuyerToken,
    orders: Orders,
    response: Response,
) -> ApiResponse[Cart]:
    cart = await orders.update_line(token, _id(line_id, "line_id"), data.quantity)
    return _private(response, cart)


@router.delete("/cart/lines/{line_id}", status_code=204)
async def remove_line(line_id: UUID, token: BuyerToken, orders: Orders) -> Response:
    await orders.remove_line(token, _id(line_id, "line_id"))
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get("/orders/checkout-quote")
async def quote(
    cart_version: UUID, token: BuyerToken, orders: Orders, response: Response
) -> ApiResponse[CheckoutQuote]:
    return _private(
        response, await orders.quote(token, _id(cart_version, "cart_version"))
    )


@router.post("/orders/checkout", status_code=201)
async def checkout(
    body: CheckoutBody,
    idempotency_key: IdempotencyKey,
    token: BuyerToken,
    orders: Orders,
    response: Response,
    request: Request,
) -> ApiResponse[Order]:
    payment_method = body.payment_method_token.get_secret_value()
    if not payment_method.strip():
        raise OrderFailure("invalid_body", 422)
    confirmation = CheckoutConfirmation(
        _id(body.cart_version, "cart_version", body=True),
        Money(
            amount_minor=body.expected_total.amount_minor,
            currency=body.expected_total.currency,
        ),
        _id(idempotency_key, "idempotency_key"),
        payment_method,
    )
    order, _ = await orders.checkout(token, confirmation)
    channel = "web" if is_web(request) else "ios"
    response.headers["Location"] = f"/api/{channel}/v1/orders/{order.order_id}"
    return _private(response, order)


@router.get("/orders/checkout-result")
async def recover(
    idempotency_key: IdempotencyKey,
    token: BuyerToken,
    orders: Orders,
    response: Response,
) -> ApiResponse[Order]:
    return _private(
        response, await orders.recover(token, _id(idempotency_key, "idempotency_key"))
    )


@router.get("/orders/{order_id}")
async def get_order(
    order_id: UUID, token: BuyerToken, orders: Orders, response: Response
) -> ApiResponse[Order]:
    return _private(response, await orders.get_order(token, _id(order_id, "order_id")))


@router.post("/orders/{order_id}/cancel")
async def cancel_order(
    order_id: UUID, token: BuyerToken, orders: Orders, response: Response
) -> ApiResponse[Order]:
    return _private(response, await orders.cancel(token, _id(order_id, "order_id")))
