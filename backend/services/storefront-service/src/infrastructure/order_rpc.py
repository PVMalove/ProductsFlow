from collections.abc import Awaitable, Callable
from datetime import UTC
from uuid import UUID

import grpc
from contracts_grpc.money_pb2 import Money as WireMoney
from contracts_grpc.rich_status import read_error_reason
from order_contracts import order_customer_pb2 as wire
from order_contracts import order_customer_pb2_grpc as services
from pydantic import ValidationError
from security_identity.keycloak_access import (
    InvalidAccessToken,
    KeycloakAccessVerifier,
    KeycloakExchange,
    KeycloakUnavailable,
)

from contracts.catalog import Money
from contracts.order import Cart, CartLine, CheckoutQuote, Order, OrderLine
from core.application.order import CheckoutConfirmation, OrderFailure
from core.application.profile import ProfileGateway
from infrastructure.grpc_resilience import GrpcCallExecutor, GrpcCircuitOpen
from infrastructure.settings import Settings

_CONFLICTS = {
    "cart_version_conflict",
    "checkout_total_changed",
    "idempotency_key_conflict",
    "idempotency_key_expired",
    "order_not_cancellable",
    "line_locked",
}


def _order_error(error: grpc.aio.AioRpcError) -> OrderFailure:
    reason = (
        read_error_reason(
            error.trailing_metadata() or (), domain="productsflow.order.v1"
        )
        or ""
    ).lower()
    match error.code():
        case grpc.StatusCode.UNAUTHENTICATED:
            return OrderFailure("invalid_token", 401)
        case grpc.StatusCode.PERMISSION_DENIED:
            return OrderFailure("order_access_denied", 403)
        case grpc.StatusCode.NOT_FOUND:
            return OrderFailure(
                "order_not_found" if reason != "cart_line_not_found" else reason, 404
            )
        case grpc.StatusCode.ABORTED | grpc.StatusCode.FAILED_PRECONDITION:
            return OrderFailure(
                reason if reason in _CONFLICTS else "order_conflict", 409
            )
        case grpc.StatusCode.INVALID_ARGUMENT:
            return OrderFailure(
                "empty_cart" if reason == "empty_cart" else "invalid_request", 400
            )
        case grpc.StatusCode.DEADLINE_EXCEEDED:
            return OrderFailure("order_timeout", 504)
        case _:
            return OrderFailure("order_unavailable", 503)


def _money(value: WireMoney) -> Money:
    if not value.HasField("amount_minor") or value.currency != "RUB":
        raise OrderFailure("invalid_order_response", 503)
    return Money(amount_minor=value.amount_minor, currency=value.currency)


def _cart(value: wire.Cart) -> Cart:
    return Cart(
        cart_id=UUID(value.cart_id) if value.HasField("cart_id") else None,
        cart_version=UUID(value.cart_version)
        if value.HasField("cart_version")
        else None,
        has_locked_lines=value.has_locked_lines,
        lines=[
            CartLine(
                line_id=UUID(item.line_id),
                product_id=UUID(item.product_id),
                quantity=item.quantity,
                locked=item.locked,
                unavailable_reason=item.unavailable_reason
                if item.HasField("unavailable_reason")
                else None,
            )
            for item in value.lines
        ],
    )


def _order(value: wire.Order) -> Order:
    try:
        status = (
            wire.OrderStatus.Name(value.status).removeprefix("ORDER_STATUS_").lower()
        )
        return Order.model_validate(
            {
                "order_id": value.order_id,
                "status": status,
                "created_at": value.created_at.ToDatetime(tzinfo=UTC),
                "total": _money(value.total),
                "failure_code": value.failure_code
                if value.HasField("failure_code")
                else None,
                "lines": [
                    OrderLine(
                        line_id=UUID(item.line_id),
                        product_id=UUID(item.product_id),
                        quantity=item.quantity,
                        unit_price=_money(item.unit_price),
                    )
                    for item in value.lines
                ],
            }
        )
    except ValueError, ValidationError:
        raise OrderFailure("invalid_order_response", 503) from None


class GrpcOrderGateway:
    def __init__(
        self,
        channel: grpc.aio.Channel,
        verifier: KeycloakAccessVerifier,
        exchange: KeycloakExchange,
        profiles: ProfileGateway,
        timeout: float,
        *,
        mutation_timeout: float | None = None,
        checkout_timeout: float | None = None,
        executor: GrpcCallExecutor | None = None,
    ) -> None:
        self._stub = services.OrderCustomerServiceStub(channel)
        self._verify = verifier
        self._exchange = exchange
        self._profiles = profiles
        self._timeout = timeout
        self._mutation_timeout = (
            mutation_timeout if mutation_timeout is not None else timeout
        )
        self._checkout_timeout = (
            checkout_timeout if checkout_timeout is not None else timeout
        )
        self._executor = executor or GrpcCallExecutor.configured("order", Settings())

    async def _call[T](
        self,
        token: str,
        call: Callable[..., Awaitable[T]],
        request: object,
        *,
        retry_read: bool = False,
        timeout: float | None = None,
    ) -> T:
        try:
            buyer = await self._verify.verify(token)
            profile = await self._profiles.get_current(token)
            if not profile.is_active or profile.user_id != buyer.user_id:
                raise OrderFailure("account_disabled", 403)
            delegated = await self._exchange.exchange(token, buyer)
            deadline = self._timeout if retry_read else self._mutation_timeout
            return await self._executor.execute(
                call,
                request,
                metadata=(("authorization", "Bearer " + delegated),),
                timeout=deadline if timeout is None else timeout,
                retry_read=retry_read,
            )
        except InvalidAccessToken:
            raise OrderFailure("invalid_token", 401) from None
        except KeycloakUnavailable, GrpcCircuitOpen:
            raise OrderFailure("order_unavailable", 503) from None
        except grpc.aio.AioRpcError as error:
            raise _order_error(error) from None

    async def get_cart(self, token: str) -> Cart:
        return _cart(
            await self._call(
                token, self._stub.GetCart, wire.GetCartRequest(), retry_read=True
            )
        )

    async def add_line(self, token: str, product_id: UUID, quantity: int) -> Cart:
        return _cart(
            await self._call(
                token,
                self._stub.AddCartLine,
                wire.AddCartLineRequest(product_id=str(product_id), quantity=quantity),
            )
        )

    async def update_line(self, token: str, line_id: UUID, quantity: int) -> Cart:
        return _cart(
            await self._call(
                token,
                self._stub.UpdateCartLineQuantity,
                wire.UpdateCartLineQuantityRequest(
                    line_id=str(line_id), quantity=quantity
                ),
            )
        )

    async def remove_line(self, token: str, line_id: UUID) -> None:
        await self._call(
            token,
            self._stub.RemoveCartLine,
            wire.RemoveCartLineRequest(line_id=str(line_id)),
        )

    async def quote(self, token: str, cart_version: UUID) -> CheckoutQuote:
        quote = await self._call(
            token,
            self._stub.GetCheckoutQuote,
            wire.GetCheckoutQuoteRequest(cart_version=str(cart_version)),
        )
        return CheckoutQuote(
            cart_version=UUID(quote.cart_version), total=_money(quote.total)
        )

    async def checkout(
        self, token: str, confirmation: CheckoutConfirmation
    ) -> tuple[Order, bool]:
        result = await self._call(
            token,
            self._stub.Checkout,
            wire.CheckoutRequest(
                idempotency_key=str(confirmation.idempotency_key),
                cart_version=str(confirmation.cart_version),
                expected_total=WireMoney(
                    amount_minor=confirmation.expected_total.amount_minor,
                    currency=confirmation.expected_total.currency,
                ),
                payment_method_token=confirmation.payment_method_token,
            ),
            timeout=self._checkout_timeout,
        )
        return _order(result.order), result.replayed

    async def recover(self, token: str, key: UUID) -> Order:
        return _order(
            await self._call(
                token,
                self._stub.GetCheckoutResult,
                wire.GetCheckoutResultRequest(idempotency_key=str(key)),
                retry_read=True,
            )
        )

    async def get_order(self, token: str, order_id: UUID) -> Order:
        return _order(
            await self._call(
                token,
                self._stub.GetOrder,
                wire.GetOrderRequest(order_id=str(order_id)),
                retry_read=True,
            )
        )

    async def cancel(self, token: str, order_id: UUID) -> Order:
        return _order(
            await self._call(
                token,
                self._stub.CancelOrder,
                wire.CancelOrderRequest(order_id=str(order_id)),
            )
        )
