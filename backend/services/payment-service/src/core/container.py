"""Composition root for Payment hosts."""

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

from core.application.commands import (
    AuthorizePaymentCommandHandler,
    CapturePaymentCommandHandler,
    VoidPaymentCommandHandler,
)
from core.application.commands.reconcile_capture import ReconcileCaptureCommandHandler
from core.application.queries import LookupPaymentQueryHandler
from infrastructure.db.engine import build_engine
from infrastructure.db.payment_repository import PaymentAuthorizationRepository
from infrastructure.db.unit_of_work import (
    PaymentCommandUnitOfWork,
    SqlPaymentUnitOfWork,
)
from infrastructure.psp.factory import build_psp_client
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
        config.payment_database_url,
        config.db_pool_size,
        config.db_max_overflow,
        config.db_pool_recycle,
    )
    sessionmaker = providers.Resource(
        async_sessionmaker, engine, expire_on_commit=False
    )
    request_session = providers.ContextLocalResource(_session, sessionmaker)
    identity_http = providers.Resource(_identity_http, config.payment_identity_base_url)
    identity = providers.Resource(IdentityClient, identity_http)
    psp = providers.Resource(build_psp_client, config.app_env)
    rabbitmq = providers.Resource(_rabbitmq, config.payment_amqp_url)
    outbox_listener = providers.Resource(_outbox_listener, config.payment_database_url)

    http_uow = providers.Factory(SqlPaymentUnitOfWork, request_session)
    payments = providers.Factory(PaymentAuthorizationRepository, request_session)
    authorize = providers.Factory(AuthorizePaymentCommandHandler, http_uow, psp)
    capture = providers.Factory(CapturePaymentCommandHandler, http_uow, psp)
    void = providers.Factory(VoidPaymentCommandHandler, http_uow)
    lookup = providers.Factory(LookupPaymentQueryHandler, payments)

    message_uow = providers.Factory(PaymentCommandUnitOfWork)
    message_authorize = providers.Factory(
        AuthorizePaymentCommandHandler, uow=message_uow, psp_client=psp
    )
    message_capture = providers.Factory(
        CapturePaymentCommandHandler, uow=message_uow, psp_client=psp
    )
    message_void = providers.Factory(VoidPaymentCommandHandler, uow=message_uow)
    message_reconcile = providers.Factory(
        ReconcileCaptureCommandHandler, uow=message_uow, psp_client=psp
    )


def build_container(settings: Settings) -> Container:
    graph = Container()
    graph.config.from_pydantic(settings)
    return graph
