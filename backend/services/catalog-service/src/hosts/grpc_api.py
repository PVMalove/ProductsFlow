"""Internal checkout quote API using the ProductsFlow Catalog Protobuf contract."""

import asyncio
import uuid
from collections.abc import Iterable
from contextlib import AsyncExitStack
from pathlib import Path
from typing import NoReturn, Protocol
from urllib.parse import urlsplit

import grpc
import httpx
import jwt
from contracts_grpc import catalog_quote_pb2 as messages
from contracts_grpc import catalog_quote_pb2_grpc as services
from contracts_grpc import catalog_read_pb2_grpc
from security_identity.keycloak_access import (
    InvalidAccessToken,
    KeycloakAccessVerifier,
    KeycloakUnavailable,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from contracts.checkout_quote import CheckoutQuoteView
from core.application.errors import (
    CheckoutQuoteProductHiddenError,
    CheckoutQuoteProductInactiveError,
    CheckoutQuoteProductNotFoundError,
)
from core.application.queries.batch_checkout_quotes import (
    MAX_BATCH_ITEMS,
    BatchCheckoutQuoteHandler,
    CheckoutQuoteItem,
    CheckoutQuoteSnapshotPort,
    InvalidCheckoutQuoteBatch,
)
from core.application.tenant_scope import (
    CATALOG_TENANT_HEADER,
    bind_catalog_tenant,
    parse_catalog_tenant,
)
from core.container import Container, build_container, resolve, resources
from hosts.grpc_read import CatalogReadService
from infrastructure.db.product_repository import ProductRepository
from infrastructure.db.tenancy import is_tenant_member
from infrastructure.read_model.cache import CardCache
from infrastructure.read_model.routing import card_shard_router
from infrastructure.settings import Settings, settings
from infrastructure.sqlserver.checkout import SqlServerCheckoutRepository
from infrastructure.sqlserver.engine import build_sqlserver_engine


class TokenVerifier(Protocol):
    async def verify_token(self, token: str) -> dict[str, object]: ...


def _reply(view: CheckoutQuoteView) -> messages.GetCheckoutQuoteReply:
    return messages.GetCheckoutQuoteReply(
        product_id=str(view.product_id),
        description=view.description,
        unit_price_kopecks=view.unit_price_kopecks,
        quantity=view.quantity,
        discount_amount=view.discount_amount,
    )


class CatalogQuoteService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        verifier: TokenVerifier,
        *,
        tenant_required: bool = False,
        sqlserver: bool = False,
        delegated_issuer: str = "",
        delegated_verifier: KeycloakAccessVerifier | None = None,
    ) -> None:
        self._sessions = sessions
        self._tenant_required = tenant_required
        self._sqlserver = sqlserver
        self._verifier = verifier
        self._delegated_issuer = delegated_issuer
        self._delegated_verifier = delegated_verifier

    async def GetCheckoutQuote(
        self,
        request: messages.GetCheckoutQuoteRequest,
        context: grpc.aio.ServicerContext,
    ) -> messages.GetCheckoutQuoteReply:
        return (await self._get_quotes((request,), context))[0]

    async def GetCheckoutQuotesBatch(
        self,
        request: messages.GetCheckoutQuotesBatchRequest,
        context: grpc.aio.ServicerContext,
    ) -> messages.GetCheckoutQuotesBatchReply:
        quotes = await self._get_quotes(request.items, context)
        return messages.GetCheckoutQuotesBatchReply(quotes=quotes)

    async def _get_quotes(
        self,
        requests: Iterable[messages.GetCheckoutQuoteRequest],
        context: grpc.aio.ServicerContext,
    ) -> list[messages.GetCheckoutQuoteReply]:
        tenant = None
        if self._tenant_required:
            try:
                tenant = parse_catalog_tenant(
                    [
                        value
                        for key, value in context.invocation_metadata()
                        if key == CATALOG_TENANT_HEADER
                    ]
                )
            except ValueError:
                await self._abort(
                    context, grpc.StatusCode.INVALID_ARGUMENT, "invalid_catalog_tenant"
                )
        actor = await self._authenticate(context)
        items: list[CheckoutQuoteItem] = []
        try:
            for request in requests:
                if len(items) >= MAX_BATCH_ITEMS:
                    raise InvalidCheckoutQuoteBatch("invalid_batch_size")
                try:
                    product_id = uuid.UUID(request.product_id)
                except ValueError as error:
                    raise InvalidCheckoutQuoteBatch("invalid_product_id") from error
                items.append(CheckoutQuoteItem(product_id, request.quantity))

            async with self._sessions() as session:
                with bind_catalog_tenant(tenant):
                    repository: CheckoutQuoteSnapshotPort
                    if self._sqlserver:
                        sqlserver = SqlServerCheckoutRepository(session, tenant)
                        allowed = await sqlserver.allows(actor)
                        repository = sqlserver
                    else:
                        allowed = tenant is None or await is_tenant_member(
                            session, tenant, actor
                        )
                        repository = ProductRepository(session)
                    if not allowed:
                        await self._abort(
                            context,
                            grpc.StatusCode.PERMISSION_DENIED,
                            "tenant_access_denied",
                        )
                    quotes = await BatchCheckoutQuoteHandler(repository).execute(items)
        except InvalidCheckoutQuoteBatch as error:
            await self._abort(context, grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except (
            CheckoutQuoteProductHiddenError,
            CheckoutQuoteProductNotFoundError,
        ) as error:
            await self._abort(context, grpc.StatusCode.NOT_FOUND, error.code.lower())
        except CheckoutQuoteProductInactiveError as error:
            await self._abort(
                context, grpc.StatusCode.FAILED_PRECONDITION, error.code.lower()
            )
        return [_reply(view) for view in quotes]

    async def _authenticate(self, context: grpc.aio.ServicerContext) -> uuid.UUID:
        values = [
            value
            for name, value in context.invocation_metadata()
            if name == "authorization"
        ]
        if len(values) != 1 or not isinstance(values[0], str):
            await self._abort(context, grpc.StatusCode.UNAUTHENTICATED, "invalid_token")
        scheme, _, token = values[0].partition(" ")
        if scheme.lower() != "bearer" or not token:
            await self._abort(context, grpc.StatusCode.UNAUTHENTICATED, "invalid_token")
        try:
            if self._delegated_verifier is not None:
                unverified = jwt.decode(token, options={"verify_signature": False})
                if unverified.get("iss") == self._delegated_issuer:
                    return (await self._delegated_verifier.verify(token)).user_id
            claims = await self._verifier.verify_token(token)
            return uuid.UUID(str(claims["sub"]))
        except KeycloakUnavailable:
            await self._abort(
                context, grpc.StatusCode.UNAVAILABLE, "keycloak_unavailable"
            )
        except (
            InvalidAccessToken,
            jwt.PyJWTError,
            ValueError,
            TypeError,
            KeyError,
            httpx.HTTPError,
        ):
            await self._abort(context, grpc.StatusCode.UNAUTHENTICATED, "invalid_token")

    @staticmethod
    async def _abort(
        context: grpc.aio.ServicerContext, status_code: grpc.StatusCode, detail: str
    ) -> NoReturn:
        await context.abort(status_code, detail)
        raise AssertionError("gRPC abort returned")


def bind_server(server: grpc.aio.Server, options: Settings) -> int:
    cert, key = options.catalog_grpc_tls_cert_path, options.catalog_grpc_tls_key_path
    if cert and key:
        credentials = grpc.ssl_server_credentials(
            [(Path(key).read_bytes(), Path(cert).read_bytes())]
        )
        return server.add_secure_port(options.catalog_grpc_bind, credentials)
    if cert or key or options.app_env.lower() in {"prod", "production"}:
        raise RuntimeError("Catalog gRPC requires both TLS certificate and key")
    return server.add_insecure_port(options.catalog_grpc_bind)


def _delegated_verifier(
    http: httpx.AsyncClient, options: Settings
) -> KeycloakAccessVerifier | None:
    issuer = options.catalog_checkout_keycloak_issuer
    jwks = options.catalog_checkout_keycloak_jwks_url
    if not issuer and not jwks:
        return None
    production = options.app_env.lower() in {"prod", "production"}
    schemes = {"https"} if production else {"https", "http"}
    if any(
        (url := urlsplit(value)).scheme not in schemes or not url.hostname
        for value in (issuer, jwks)
    ):
        raise RuntimeError(
            "Catalog checkout requires a trusted Keycloak issuer and JWKS"
        )
    return KeycloakAccessVerifier(
        http,
        issuer=issuer,
        jwks_url=jwks,
        audience="catalog-checkout",
        authorized_party="order-api",
        scope="checkout-quote",
    )


async def main(container: Container | None = None) -> None:
    graph = container if container is not None else build_container(settings)
    options = Settings(**graph.config())
    async with AsyncExitStack() as contexts:
        sqlserver = bool(options.catalog_sqlserver_database_url)
        if sqlserver:
            engine = build_sqlserver_engine(options)
            contexts.push_async_callback(engine.dispose)
            sessions = async_sessionmaker(engine)
        else:
            await contexts.enter_async_context(
                resources(graph.engine, graph.sessionmaker)
            )
            sessions = await resolve(graph.sessionmaker)
        async with resources(graph.identity_http, graph.identity, graph.open_search):
            http = await resolve(graph.identity_http)
            identity = await resolve(graph.identity)
            await identity.preload()
            server = grpc.aio.server(
                options=(("grpc.max_receive_message_length", 256 * 1024),)
            )
            services.add_CatalogQuoteServiceServicer_to_server(
                CatalogQuoteService(
                    sessions,
                    identity,
                    tenant_required=options.catalog_tenant_required,
                    sqlserver=sqlserver,
                    delegated_issuer=options.catalog_checkout_keycloak_issuer,
                    delegated_verifier=_delegated_verifier(http, options),
                ),
                server,
            )
            search = await resolve(graph.open_search)
            token_file = options.catalog_grpc_read_token_file
            token = Path(token_file).read_text().strip() if token_file else ""
            if token:
                router = None
                if (
                    options.catalog_read_model_database_url
                    or options.catalog_read_model_sharding
                ):
                    router = await contexts.enter_async_context(
                        card_shard_router(options, read_replicas=True)
                    )
                if sqlserver and router is None:
                    raise ValueError(
                        "SQL Server mode requires PostgreSQL read model for gRPC cards"
                    )
                card_cache = None
                cache_options = options.catalog_read_model_cache
                if router is not None and cache_options is not None:
                    await contexts.enter_async_context(resources(graph.redis))
                    redis = await resolve(graph.redis)
                    registry = options.catalog_read_model_sharding
                    card_cache = CardCache(
                        redis,
                        cache_options,
                        registry.registry_version if registry else 1,
                    )
                    contexts.push_async_callback(card_cache.close)
                signer = await contexts.enter_async_context(
                    (await resolve(graph.storage)).image_url_signer()
                )
                catalog_read_pb2_grpc.add_CatalogReadServiceServicer_to_server(
                    CatalogReadService(
                        sessions,
                        signer,
                        options.minio_bucket_name_product,
                        search,
                        token,
                        tenant_required=options.catalog_tenant_required,
                        card_router=router,
                        card_cache=card_cache,
                    ),
                    server,
                )
            bind_server(server, options)
            await server.start()
            try:
                await server.wait_for_termination()
            finally:
                await server.stop(grace=5)


if __name__ == "__main__":
    asyncio.run(main())
