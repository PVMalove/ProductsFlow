"""Composition root for Order hosts."""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from inspect import isawaitable
from pathlib import Path
from typing import TypeVar

import aio_pika
import grpc
import httpx
from aio_pika.abc import AbstractRobustConnection
from dependency_injector import containers, providers
from persistence_postgres.outbox.listener import OutboxListener, to_asyncpg_dsn
from security_identity.identity_client import IdentityClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from core.application.commands import (
    AddCartLineCommandHandler,
    CancelOrderCommandHandler,
    CheckoutCommandHandler,
    RemoveCartLineCommandHandler,
    UpdateCartLineQuantityCommandHandler,
)
from core.application.commands.confirmed_checkout import ConfirmedCheckoutHandler
from core.application.queries import GetCartQueryHandler, GetOrderQueryHandler
from infrastructure.clock import utc_now
from infrastructure.db.cart_repository import CartRepository
from infrastructure.db.engine import build_engine
from infrastructure.db.order_repository import OrderRepository
from infrastructure.db.unit_of_work import SqlOrderServiceUnitOfWork
from infrastructure.http.catalog_client import CatalogClient
from infrastructure.rpc.catalog_client import GrpcCatalogClient
from settings import Settings

T = TypeVar("T")
COMMAND_WAKEUP_CHANNEL = "reservation_outbox_inserted"


async def resolve(provider: providers.Provider[T]) -> T:
    value = provider()
    return await value if isawaitable(value) else value


@asynccontextmanager
async def resources(*group: providers.BaseResource) -> AsyncIterator[None]:
    async with AsyncExitStack() as stack:
        for resource in group:
            active: providers.Provider = resource
            while active.last_overriding is not None:
                active = active.last_overriding
            if isinstance(active, providers.BaseResource):
                stack.push_async_callback(_shutdown, active)
            await resolve(resource)
        yield


async def _shutdown(resource: providers.BaseResource) -> None:
    result = resource.shutdown()
    if isawaitable(result):
        await result


async def _engine(
    url: str, pool_size: int, max_overflow: int, pool_recycle: int
) -> AsyncIterator[AsyncEngine]:
    engine = build_engine(
        url, pool_size=pool_size, max_overflow=max_overflow, pool_recycle=pool_recycle
    )
    try:
        yield engine
    finally:
        await engine.dispose()


async def _session(
    sessions: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with sessions() as session:
        yield session


async def _http(
    base_url: str = "", timeout: float = 5.0
) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(base_url=base_url, timeout=timeout) as transport:
        yield transport


async def _catalog(
    base_url: str,
    target: str,
    root: str,
    environment: str,
    timeout: float,
) -> AsyncIterator[CatalogClient | GrpcCatalogClient]:
    if not target:
        async with _http_client(base_url) as transport:
            yield CatalogClient(transport)
        return

    async with asynccontextmanager(_grpc_catalog)(
        target, root, environment, timeout
    ) as client:
        yield client


async def _grpc_catalog(
    target: str, root: str, environment: str, timeout: float
) -> AsyncIterator[GrpcCatalogClient]:
    if root or environment.lower() in {"prod", "production"}:
        root_cert = Path(root).read_bytes() if root else None
        channel = grpc.aio.secure_channel(
            target, grpc.ssl_channel_credentials(root_cert)
        )
    else:
        channel = grpc.aio.insecure_channel(target)
    async with channel:
        yield GrpcCatalogClient(channel, timeout)


_http_client = asynccontextmanager(_http)


async def _rabbitmq(url: str) -> AsyncIterator[AbstractRobustConnection]:
    connection = await aio_pika.connect_robust(url)
    async with connection:
        yield connection


async def _outbox_listener(url: str, **options: str) -> AsyncIterator[OutboxListener]:
    async with OutboxListener(to_asyncpg_dsn(url), **options) as listener:
        yield listener


class Container(containers.DeclarativeContainer):
    config = providers.Configuration()
    engine = providers.Resource(
        _engine,
        config.order_database_url,
        config.db_pool_size,
        config.db_max_overflow,
        config.db_pool_recycle,
    )
    sessionmaker = providers.Resource(
        async_sessionmaker, engine, expire_on_commit=False
    )
    request_session = providers.ContextLocalResource(_session, sessionmaker)
    identity_http = providers.Resource(_http, config.order_identity_base_url)
    identity = providers.Resource(IdentityClient, identity_http)
    profile_http = providers.Resource(_http)
    catalog = providers.Resource(
        _catalog,
        config.order_catalog_base_url,
        config.order_catalog_grpc_target,
        config.order_catalog_grpc_root_cert_path,
        config.app_env,
        config.order_catalog_grpc_timeout_seconds,
    )
    customer_catalog = providers.Resource(
        _grpc_catalog,
        config.order_catalog_grpc_target,
        config.order_catalog_grpc_root_cert_path,
        config.app_env,
        config.order_catalog_grpc_timeout_seconds,
    )
    rabbitmq = providers.Resource(_rabbitmq, config.order_amqp_url)
    outbox_listener = providers.Resource(_outbox_listener, config.order_database_url)
    command_listener = providers.Resource(
        _outbox_listener,
        config.order_database_url,
        channel=COMMAND_WAKEUP_CHANNEL,
    )

    uow = providers.Factory(SqlOrderServiceUnitOfWork, request_session)
    cart_repository = providers.Factory(CartRepository, request_session)
    order_repository = providers.Factory(OrderRepository, request_session)
    add_cart_line = providers.Factory(AddCartLineCommandHandler, uow)
    update_cart_line = providers.Factory(UpdateCartLineQuantityCommandHandler, uow)
    remove_cart_line = providers.Factory(RemoveCartLineCommandHandler, uow)
    get_cart = providers.Factory(GetCartQueryHandler, cart_repository)
    get_order = providers.Factory(GetOrderQueryHandler, order_repository)
    checkout = providers.Factory(CheckoutCommandHandler, uow, catalog, utc_now)
    confirmed_checkout = providers.Factory(
        ConfirmedCheckoutHandler, uow, catalog, utc_now
    )
    cancel_order = providers.Factory(CancelOrderCommandHandler, uow)


def build_container(settings: Settings) -> Container:
    graph = Container()
    graph.config.from_pydantic(settings)
    return graph
