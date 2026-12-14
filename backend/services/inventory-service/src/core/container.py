"""Composition root for Inventory hosts."""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from inspect import isawaitable
from typing import TypeVar

import aio_pika
import httpx
from aio_pika.abc import AbstractRobustConnection
from dependency_injector import containers, providers
from persistence_postgres.outbox.listener import OutboxListener, to_asyncpg_dsn
from security_identity.identity_client import IdentityClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from core.application.commands import AdjustInventoryStockCommandHandler
from core.application.commands.allocate_inventory_reservation import (
    AllocateInventoryReservationCommandHandler,
)
from core.application.commands.initialize_inventory import (
    InitializeInventoryCommandHandler,
)
from core.application.commands.release_inventory_reservation import (
    ReleaseInventoryReservationCommandHandler,
)
from core.application.commands.reserve_inventory_lines import (
    ReserveInventoryLinesCommandHandler,
)
from core.application.queries.get_stock import GetStockQueryHandler
from infrastructure.db.engine import build_engine
from infrastructure.db.inventory_repository import InventoryRepository
from infrastructure.db.reservation_repository import ReservationRepository
from infrastructure.db.unit_of_work import SqlInventoryUnitOfWork
from infrastructure.metrics.cqrs import ObservedHandler
from infrastructure.mongo.read_model import open_read_model
from settings import Settings

T = TypeVar("T")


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


async def _read_engine(
    url: str, pool_size: int, max_overflow: int, pool_recycle: int
) -> AsyncIterator[AsyncEngine | None]:
    if not url:
        yield None
        return
    async with asynccontextmanager(_engine)(
        url, pool_size, max_overflow, pool_recycle
    ) as engine:
        yield engine


async def _identity_http(url: str) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(base_url=url) as client:
        yield client


async def _rabbitmq(url: str) -> AsyncIterator[AbstractRobustConnection]:
    connection = await aio_pika.connect_robust(url)
    async with connection:
        yield connection


async def _outbox_listener(url: str) -> AsyncIterator[OutboxListener]:
    async with OutboxListener(to_asyncpg_dsn(url)) as listener:
        yield listener


class Container(containers.DeclarativeContainer):
    config = providers.Configuration()
    engine = providers.Resource(
        _engine,
        config.inventory_database_url,
        config.db_pool_size,
        config.db_max_overflow,
        config.db_pool_recycle,
    )
    read_engine = providers.Resource(
        _read_engine,
        config.inventory_read_database_url,
        config.db_pool_size,
        config.db_max_overflow,
        config.db_pool_recycle,
    )
    sessionmaker = providers.Resource(
        async_sessionmaker, engine, expire_on_commit=False
    )
    request_session = providers.ContextLocalResource(_session, sessionmaker)
    identity_http = providers.Resource(
        _identity_http, config.inventory_identity_base_url
    )
    identity = providers.Resource(IdentityClient, identity_http)
    projection_reader = providers.Resource(
        open_read_model,
        config.inventory_mongo_url,
        config.inventory_mongo_database,
        config.inventory_mongo_write_concern,
        config.inventory_mongo_read_preference,
        config.inventory_mongo_max_staleness_seconds,
    )
    rabbitmq = providers.Resource(_rabbitmq, config.inventory_amqp_url)
    outbox_listener = providers.Resource(
        _outbox_listener, config.inventory_database_url
    )

    uow = providers.Factory(SqlInventoryUnitOfWork, request_session)
    stock_reader = providers.Factory(
        InventoryRepository, request_session, read_engine=read_engine
    )
    initialize_stock = providers.Factory(
        ObservedHandler,
        providers.Factory(InitializeInventoryCommandHandler, uow),
        "CreateZeroInventoryCommand",
        "command",
    )
    adjust_stock = providers.Factory(
        ObservedHandler,
        providers.Factory(AdjustInventoryStockCommandHandler, uow),
        "AdjustInventoryStockCommand",
        "command",
    )
    get_stock = providers.Factory(
        ObservedHandler,
        providers.Factory(GetStockQueryHandler, stock_reader),
        "GetStockQuery",
        "query",
    )

    message_inventory = providers.Factory(InventoryRepository)
    message_reservations = providers.Factory(ReservationRepository)
    reserve = providers.Factory(
        ReserveInventoryLinesCommandHandler,
        inventory_repo=message_inventory,
        reservation_repo=message_reservations,
        ttl_minutes=config.inventory_reservation_ttl_minutes,
    )
    release = providers.Factory(
        ReleaseInventoryReservationCommandHandler,
        inventory_repo=message_inventory,
        reservation_repo=message_reservations,
    )
    allocate = providers.Factory(
        AllocateInventoryReservationCommandHandler,
        reservation_repo=message_reservations,
    )


def build_container(settings: Settings) -> Container:
    graph = Container()
    graph.config.from_pydantic(settings)
    return graph
