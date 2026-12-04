"""Order customer gRPC transport for the Storefront BFF."""

import asyncio
from contextlib import AsyncExitStack
from pathlib import Path
from typing import NoReturn
from urllib.parse import urlsplit
from uuid import UUID

import grpc
import httpx
from google.protobuf.timestamp_pb2 import Timestamp
from google.rpc import error_details_pb2, status_pb2
from kernel_domain.errors import ErrorType
from kernel_domain.result import Result
from kernel_platform.grpc_contracts import order_customer_pb2 as wire
from kernel_platform.grpc_contracts import order_customer_pb2_grpc as services
from kernel_platform.grpc_contracts.money_pb2 import Money
from kernel_platform.security import Actor, ActorRole
from kernel_platform.security.keycloak_access import (
    InvalidAccessToken,
    KeycloakAccessVerifier,
    KeycloakExchange,
    KeycloakUnavailable,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from contracts.order import OrderView
from core.application.checkout_quote import MAX_TOTAL_MINOR
from core.application.commands import (
    AddCartLineCommand,
    AddCartLineCommandHandler,
    CancelOrderCommand,
    CancelOrderCommandHandler,
    CheckoutCommand,
    RemoveCartLineCommand,
    RemoveCartLineCommandHandler,
    UpdateCartLineQuantityCommand,
    UpdateCartLineQuantityCommandHandler,
)
from core.application.commands.confirmed_checkout import (
    CheckoutConfirmation,
    ConfirmedCheckoutHandler,
)
from core.application.errors import (
    CartAccessDeniedError,
    CartLineNotFoundError,
    CatalogUnavailableError,
)
from core.application.ports import CatalogQuotePort
from core.application.queries import GetOrderQuery, GetOrderQueryHandler
from core.application.queries.confirmed_checkout import checkout_quote, checkout_result
from core.domain.entities.cart import Cart
from infrastructure.clock import utc_now
from infrastructure.db.cart_repository import CartRepository
from infrastructure.db.engine import build_engine
from infrastructure.db.order_repository import OrderRepository
from infrastructure.db.unit_of_work import SqlOrderServiceUnitOfWork
from infrastructure.rpc.catalog_client import GrpcCatalogClient
from infrastructure.rpc.delegating_catalog import DelegatingCatalogClient
from settings import settings

_STATUS = {
    ErrorType.VALIDATION: grpc.StatusCode.INVALID_ARGUMENT,
    ErrorType.FORBIDDEN: grpc.StatusCode.PERMISSION_DENIED,
    ErrorType.NOT_FOUND: grpc.StatusCode.NOT_FOUND,
    ErrorType.CONFLICT: grpc.StatusCode.FAILED_PRECONDITION,
    ErrorType.UNAUTHORIZED: grpc.StatusCode.UNAUTHENTICATED,
}
_ORDER_STATUS = {
    "pending": wire.ORDER_STATUS_PENDING,
    "completed": wire.ORDER_STATUS_COMPLETED,
    "cancelled": wire.ORDER_STATUS_CANCELLED,
    "expired": wire.ORDER_STATUS_EXPIRED,
    "failed": wire.ORDER_STATUS_FAILED,
}
_SIMULATOR_METHODS = frozenset({"success", "decline", "timeout", "unknown_capture"})


async def _abort(
    context: grpc.aio.ServicerContext, status: grpc.StatusCode, reason: str
) -> NoReturn:
    status_detail = status_pb2.Status(code=status.value[0], message=reason.upper())
    status_detail.details.add().Pack(
        error_details_pb2.ErrorInfo(
            reason=reason.upper(), domain="productsflow.order.v1"
        )
    )
    await context.abort(
        status,
        reason.upper(),
        trailing_metadata=(
            ("grpc-status-details-bin", status_detail.SerializeToString()),
        ),
    )
    raise AssertionError("gRPC abort returned")


async def _value[T](result: Result[T], context: grpc.aio.ServicerContext) -> T:
    if result.is_err:
        error = result.error
        await _abort(
            context, _STATUS.get(error.type, grpc.StatusCode.INTERNAL), error.code
        )
    return result.value


async def _id(raw: str, field: str, context: grpc.aio.ServicerContext) -> UUID:
    try:
        value = UUID(raw)
        if not value.int:
            raise ValueError
        return value
    except ValueError:
        await _abort(context, grpc.StatusCode.INVALID_ARGUMENT, f"invalid_{field}")


def _cart_wire(cart: Cart | None) -> wire.Cart:
    if cart is None:
        return wire.Cart()
    return wire.Cart(
        cart_id=str(cart.id.value),
        cart_version=str(cart.version),
        has_locked_lines=cart.has_locked_lines(),
        lines=[
            wire.CartLine(
                line_id=str(line.id),
                product_id=str(line.product_id),
                quantity=line.quantity,
                locked=line.locked_by_order_id is not None,
                unavailable_reason=line.unavailable_reason,
            )
            for line in cart.lines
        ],
    )


def _order_wire(order: OrderView) -> wire.Order:
    created = Timestamp()
    created.FromDatetime(order.created_at)
    total = sum(line.quantity * line.unit_price_kopecks for line in order.lines)
    return wire.Order(
        order_id=str(order.id),
        status=_ORDER_STATUS[order.status],
        created_at=created,
        total=Money(amount_minor=total, currency="RUB"),
        failure_code=order.failure_reason,
        lines=[
            wire.OrderLine(
                line_id=str(line.id),
                product_id=str(line.product_id),
                quantity=line.quantity,
                unit_price=Money(amount_minor=line.unit_price_kopecks, currency="RUB"),
            )
            for line in order.lines
        ],
    )


class OrderCustomerService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        verifier: KeycloakAccessVerifier,
        catalog: CatalogQuotePort,
        *,
        simulate_payment: bool,
    ) -> None:
        self._sessions = sessions
        self._verifier = verifier
        self._catalog = catalog
        self._simulate_payment = simulate_payment

    async def _buyer(self, context: grpc.aio.ServicerContext) -> tuple[Actor, str]:
        metadata = context.invocation_metadata()
        if any(key == "x-catalog-tenant" and value for key, value in metadata):
            await _abort(
                context, grpc.StatusCode.INVALID_ARGUMENT, "unsupported_tenant"
            )
        tokens = [value for key, value in metadata if key == "authorization"]
        if len(tokens) != 1 or not isinstance(tokens[0], str):
            await _abort(context, grpc.StatusCode.UNAUTHENTICATED, "unauthenticated")
        scheme, _, token = tokens[0].partition(" ")
        if scheme.lower() != "bearer" or not token:
            await _abort(context, grpc.StatusCode.UNAUTHENTICATED, "unauthenticated")
        try:
            subject = await self._verifier.verify(token)
        except InvalidAccessToken:
            await _abort(context, grpc.StatusCode.UNAUTHENTICATED, "unauthenticated")
        except KeycloakUnavailable:
            await _abort(context, grpc.StatusCode.UNAVAILABLE, "keycloak_unavailable")
        return Actor(id=subject.user_id, role=ActorRole.USER), token

    async def GetCart(
        self, request: wire.GetCartRequest, context: grpc.aio.ServicerContext
    ) -> wire.Cart:
        actor, _ = await self._buyer(context)
        async with self._sessions() as session:
            return _cart_wire(await CartRepository(session).get_for_user(actor.id))

    async def AddCartLine(
        self, request: wire.AddCartLineRequest, context: grpc.aio.ServicerContext
    ) -> wire.Cart:
        actor, _ = await self._buyer(context)
        product_id = await _id(request.product_id, "product_id", context)
        async with self._sessions() as session:
            handler = AddCartLineCommandHandler(SqlOrderServiceUnitOfWork(session))
            await _value(
                await handler.execute(
                    AddCartLineCommand(actor, product_id, request.quantity)
                ),
                context,
            )
            return _cart_wire(await CartRepository(session).get_for_user(actor.id))

    async def UpdateCartLineQuantity(
        self,
        request: wire.UpdateCartLineQuantityRequest,
        context: grpc.aio.ServicerContext,
    ) -> wire.Cart:
        actor, _ = await self._buyer(context)
        line_id = await _id(request.line_id, "line_id", context)
        async with self._sessions() as session:
            handler = UpdateCartLineQuantityCommandHandler(
                SqlOrderServiceUnitOfWork(session)
            )
            try:
                await _value(
                    await handler.execute(
                        UpdateCartLineQuantityCommand(actor, line_id, request.quantity)
                    ),
                    context,
                )
            except CartAccessDeniedError:
                await _abort(
                    context, grpc.StatusCode.PERMISSION_DENIED, "cart_access_denied"
                )
            except CartLineNotFoundError:
                await _abort(context, grpc.StatusCode.NOT_FOUND, "cart_line_not_found")
            return _cart_wire(await CartRepository(session).get_for_user(actor.id))

    async def RemoveCartLine(
        self, request: wire.RemoveCartLineRequest, context: grpc.aio.ServicerContext
    ) -> wire.RemoveCartLineResponse:
        actor, _ = await self._buyer(context)
        line_id = await _id(request.line_id, "line_id", context)
        async with self._sessions() as session:
            handler = RemoveCartLineCommandHandler(SqlOrderServiceUnitOfWork(session))
            try:
                await _value(
                    await handler.execute(RemoveCartLineCommand(actor, line_id)),
                    context,
                )
            except CartAccessDeniedError:
                await _abort(
                    context, grpc.StatusCode.PERMISSION_DENIED, "cart_access_denied"
                )
            except CartLineNotFoundError:
                await _abort(context, grpc.StatusCode.NOT_FOUND, "cart_line_not_found")
        return wire.RemoveCartLineResponse()

    async def GetCheckoutQuote(
        self, request: wire.GetCheckoutQuoteRequest, context: grpc.aio.ServicerContext
    ) -> wire.CheckoutQuote:
        actor, token = await self._buyer(context)
        version = await _id(request.cart_version, "cart_version", context)
        async with self._sessions() as session:
            try:
                result = await checkout_quote(
                    SqlOrderServiceUnitOfWork(session),
                    self._catalog,
                    user_id=actor.id,
                    version=version,
                    bearer_token=token,
                )
            except CatalogUnavailableError:
                await _abort(
                    context, grpc.StatusCode.UNAVAILABLE, "catalog_unavailable"
                )
        amount = await _value(result, context)
        return wire.CheckoutQuote(
            cart_version=str(version),
            total=Money(amount_minor=amount, currency="RUB"),
        )

    async def Checkout(
        self, request: wire.CheckoutRequest, context: grpc.aio.ServicerContext
    ) -> wire.CheckoutResponse:
        actor, token = await self._buyer(context)
        if not self._simulate_payment:
            await _abort(
                context, grpc.StatusCode.UNAVAILABLE, "checkout_provider_unavailable"
            )
        key = await _id(request.idempotency_key, "idempotency_key", context)
        version = await _id(request.cart_version, "cart_version", context)
        amount = request.expected_total.amount_minor
        if (
            not 0 < amount <= MAX_TOTAL_MINOR
            or request.expected_total.currency != "RUB"
            or request.payment_method_token not in _SIMULATOR_METHODS
        ):
            await _abort(
                context,
                grpc.StatusCode.INVALID_ARGUMENT,
                "invalid_checkout_confirmation",
            )
        async with self._sessions() as session:
            handler = ConfirmedCheckoutHandler(
                SqlOrderServiceUnitOfWork(session), self._catalog, utc_now
            )
            try:
                result = await handler.execute(
                    CheckoutCommand(actor, str(key), token),
                    CheckoutConfirmation(version, amount, request.payment_method_token),
                )
            except CatalogUnavailableError:
                await _abort(
                    context, grpc.StatusCode.UNAVAILABLE, "catalog_unavailable"
                )
        execution = await _value(result, context)
        return wire.CheckoutResponse(
            order=_order_wire(execution.order), replayed=execution.replayed
        )

    async def GetCheckoutResult(
        self, request: wire.GetCheckoutResultRequest, context: grpc.aio.ServicerContext
    ) -> wire.Order:
        actor, _ = await self._buyer(context)
        key = await _id(request.idempotency_key, "idempotency_key", context)
        async with self._sessions() as session:
            result = await checkout_result(
                SqlOrderServiceUnitOfWork(session), actor.id, key
            )
        return _order_wire(await _value(result, context))

    async def GetOrder(
        self, request: wire.GetOrderRequest, context: grpc.aio.ServicerContext
    ) -> wire.Order:
        actor, _ = await self._buyer(context)
        order_id = await _id(request.order_id, "order_id", context)
        async with self._sessions() as session:
            result = await GetOrderQueryHandler(OrderRepository(session)).execute(
                GetOrderQuery(order_id, actor.id)
            )
        return _order_wire(await _value(result, context))

    async def CancelOrder(
        self, request: wire.CancelOrderRequest, context: grpc.aio.ServicerContext
    ) -> wire.Order:
        actor, _ = await self._buyer(context)
        order_id = await _id(request.order_id, "order_id", context)
        async with self._sessions() as session:
            result = await CancelOrderCommandHandler(
                SqlOrderServiceUnitOfWork(session)
            ).execute(CancelOrderCommand(actor, order_id))
        return _order_wire(await _value(result, context))


def _bind(server: grpc.aio.Server, *, production: bool) -> None:
    key, cert = (
        settings.order_customer_tls_key_file,
        settings.order_customer_tls_cert_file,
    )
    if key and cert:
        credentials = grpc.ssl_server_credentials(
            [(Path(key).read_bytes(), Path(cert).read_bytes())]
        )
        server.add_secure_port(settings.order_customer_grpc_bind, credentials)
    elif production or key or cert:
        raise RuntimeError("Order customer gRPC requires a TLS certificate and key")
    else:
        server.add_insecure_port(settings.order_customer_grpc_bind)


async def main() -> None:
    issuer = settings.order_customer_keycloak_issuer
    jwks_url = settings.order_customer_keycloak_jwks_url
    production = settings.app_env.lower() in {"prod", "production"}
    allowed_schemes = {"https"} if production else {"https", "http"}
    if (
        any(
            (url := urlsplit(value)).scheme not in allowed_schemes or not url.hostname
            for value in (issuer, jwks_url)
        )
        or not settings.order_catalog_grpc_target
    ):
        raise RuntimeError("Order customer gRPC requires Keycloak and Catalog gRPC")
    secret = Path(settings.order_catalog_exchange_secret_file).read_text().strip()
    if not secret:
        raise RuntimeError("Order Catalog exchange client secret is empty")

    engine = build_engine(settings.order_database_url)
    try:
        async with AsyncExitStack() as stack:
            http = await stack.enter_async_context(httpx.AsyncClient(timeout=5))
            verifier = KeycloakAccessVerifier(
                http,
                issuer=issuer,
                jwks_url=jwks_url,
                audience="order-api",
                authorized_party="productsflow-bff",
                scope="order-access",
            )
            exchange = KeycloakExchange(
                http,
                issuer=issuer,
                jwks_url=jwks_url,
                client_id="order-api",
                client_secret=secret,
                audience="catalog-checkout",
                scope="checkout-quote",
            )
            ca = settings.order_catalog_grpc_root_cert_path
            target = settings.order_catalog_grpc_target
            if production or ca:
                root = Path(ca).read_bytes() if ca else None
                channel = grpc.aio.secure_channel(
                    target, grpc.ssl_channel_credentials(root)
                )
            else:
                channel = grpc.aio.insecure_channel(target)
            await stack.enter_async_context(channel)
            gateway = DelegatingCatalogClient(
                GrpcCatalogClient(channel, settings.order_catalog_grpc_timeout_seconds),
                verifier,
                exchange,
            )
            server = grpc.aio.server(
                options=(("grpc.max_receive_message_length", 4096),)
            )
            services.add_OrderCustomerServiceServicer_to_server(
                OrderCustomerService(
                    async_sessionmaker(engine, expire_on_commit=False),
                    verifier,
                    gateway,
                    simulate_payment=settings.app_env.lower()
                    in {"dev", "development", "test", "testing", "e2e", "local"},
                ),
                server,
            )
            _bind(server, production=production)
            await server.start()
            try:
                await server.wait_for_termination()
            finally:
                await server.stop(grace=5)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
