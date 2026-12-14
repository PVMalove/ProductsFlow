"""Composition root for Identity hosts."""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial
from inspect import isawaitable
from typing import TypeVar

import aio_pika
import httpx
from aio_pika.abc import AbstractRobustConnection
from dependency_injector import containers, providers
from persistence_postgres.outbox.listener import OutboxListener, to_asyncpg_dsn
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from core.application.commands import (
    ActivateUserCommandHandler,
    ChangePasswordCommandHandler,
    DeactivateUserCommandHandler,
    DeleteAccountCommandHandler,
    LoginCommandHandler,
    RegisterUserCommandHandler,
)
from core.application.commands.enqueue_historical_reconciliations import (
    EnqueueHistoricalReconciliationsHandler,
)
from core.application.queries import (
    GetCurrentUserHandler,
    GetGlobalAuditQueryHandler,
    GetPersonalAuditQueryHandler,
    ListUsersQueryHandler,
)
from infrastructure.db.audit import SqlUserAuditReader
from infrastructure.db.deactivation import DeactivationOperations
from infrastructure.db.engine import build_engine
from infrastructure.db.historical_reconciliation import SqlHistoricalReconciliations
from infrastructure.db.unit_of_work import SqlIdentityUnitOfWork
from infrastructure.db.user_repository import SqlUserQueryRepository
from infrastructure.security.password_hasher import BcryptPasswordHasher
from infrastructure.security.tokens import create_access_token
from infrastructure.security.verifier import LocalTokenVerifier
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


async def _rabbitmq(url: str) -> AsyncIterator[AbstractRobustConnection]:
    connection = await aio_pika.connect_robust(url)
    async with connection:
        yield connection


async def _http(timeout: float) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(timeout=timeout) as client:
        yield client


async def _outbox_listener(url: str) -> AsyncIterator[OutboxListener]:
    async with OutboxListener(to_asyncpg_dsn(url)) as listener:
        yield listener


class Container(containers.DeclarativeContainer):
    config = providers.Configuration()
    engine = providers.Resource(
        _engine,
        config.identity_database_url,
        config.db_pool_size,
        config.db_max_overflow,
        config.db_pool_recycle,
    )
    sessionmaker = providers.Resource(
        async_sessionmaker, engine, expire_on_commit=False
    )
    request_session = providers.ContextLocalResource(_session, sessionmaker)
    rabbitmq = providers.Resource(_rabbitmq, config.identity_amqp_url)
    outbox_listener = providers.Resource(_outbox_listener, config.identity_database_url)
    keycloak_http = providers.Resource(_http, 4.0)
    profile_http = providers.Resource(_http, 5.0)
    token_verifier = providers.Factory(
        LocalTokenVerifier, config.identity_jwt_private_key_path
    )
    token_signer = providers.Factory(
        partial,
        create_access_token,
        key_path=config.identity_jwt_private_key_path,
        ttl_hours=config.identity_access_token_ttl_hours,
    )

    uow = providers.Factory(SqlIdentityUnitOfWork, request_session)
    users = providers.Factory(SqlUserQueryRepository, request_session)
    audit = providers.Factory(SqlUserAuditReader, request_session)
    operations = providers.Factory(DeactivationOperations, request_session)
    hasher = providers.Factory(BcryptPasswordHasher)
    register = providers.Factory(RegisterUserCommandHandler, uow, hasher)
    login = providers.Factory(LoginCommandHandler, uow, hasher)
    change_password = providers.Factory(ChangePasswordCommandHandler, uow, hasher)
    activate = providers.Factory(ActivateUserCommandHandler, uow)
    deactivate = providers.Factory(DeactivateUserCommandHandler, uow, operations)
    delete_account = providers.Factory(DeleteAccountCommandHandler, uow)
    list_users = providers.Factory(ListUsersQueryHandler, users)
    global_audit = providers.Factory(GetGlobalAuditQueryHandler, audit)
    personal_audit = providers.Factory(GetPersonalAuditQueryHandler, audit, users)
    current_user = providers.Factory(GetCurrentUserHandler, users)
    reconciliations = providers.Factory(
        SqlHistoricalReconciliations,
        request_session,
        config.identity_profile_keycloak_issuer,
    )
    enqueue_reconciliations = providers.Factory(
        EnqueueHistoricalReconciliationsHandler, uow, reconciliations
    )


def build_container(settings: Settings) -> Container:
    container = Container()
    container.config.from_pydantic(settings)
    return container
