"""Composition root for Support hosts."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from functools import partial
from inspect import isawaitable
from pathlib import Path
from typing import TypeVar

import aio_pika
import httpx
from aio_pika.abc import AbstractRobustConnection
from dependency_injector import containers, providers
from persistence_postgres.outbox.listener import OutboxListener, to_asyncpg_dsn
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from core.application.commands import (
    AddTicketMessageCommandHandler,
    ChangeTicketStatusCommandHandler,
    CreateTicketCommandHandler,
    DeleteTicketMessageCommandHandler,
    EditTicketMessageCommandHandler,
)
from core.application.commands.accept_intake import AcceptSupportIntakeCommandHandler
from core.application.commands.issue_telegram_grant import (
    IssueTelegramGrantCommandHandler,
)
from core.application.queries import (
    GetTicketDetailQueryHandler,
    ListAdminTicketsQueryHandler,
    ListTicketsQueryHandler,
)
from core.application.queries.get_intake import GetSupportIntakeQueryHandler
from infrastructure.audio.storage import configured_audio_storage
from infrastructure.board_signals import BoardSignals
from infrastructure.cqrs_metrics import ObservedHandler, SupportApplicationMetrics
from infrastructure.db.engine import build_engine
from infrastructure.db.intake_gateway import SqlSupportIntake
from infrastructure.db.telegram import SqlTelegramGrants
from infrastructure.db.ticket_repository import TicketRepository
from infrastructure.db.unit_of_work import SqlSupportUnitOfWork
from infrastructure.db.user_projection import SqlUserProjection
from infrastructure.security.tokens import verified_user_id
from infrastructure.settings import Settings
from infrastructure.telegram_bot import TelegramBot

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
    url: str,
    pool_size: int,
    max_overflow: int,
    pool_recycle: int,
    read_only: bool = False,
) -> AsyncIterator[AsyncEngine | None]:
    if not url.strip():
        yield None
        return
    engine = build_engine(
        url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_recycle=pool_recycle,
        read_only=read_only,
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


async def _outbox_listener(url: str) -> AsyncIterator[OutboxListener]:
    async with OutboxListener(to_asyncpg_dsn(url)) as listener:
        yield listener


async def _redis(
    url: str, connect_timeout: int = 3, socket_timeout: int | None = None
) -> AsyncIterator[Redis | None]:
    if not url:
        yield None
        return
    client = Redis.from_url(
        url, socket_connect_timeout=connect_timeout, socket_timeout=socket_timeout
    )
    try:
        yield client
    finally:
        await client.aclose()


def _signals(redis: Redis | None, channel: str) -> BoardSignals | None:
    return BoardSignals(redis, channel) if redis is not None else None


async def _listen(signals: BoardSignals | None) -> AsyncIterator[None]:
    if signals is None:
        yield
        return
    task = asyncio.create_task(signals.listen())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


def _telegram_secret(path: str) -> str:
    if not path:
        return ""
    secret = Path(path).read_text().strip()
    if not secret or not secret.isascii():
        raise RuntimeError("Support Telegram webhook secret is missing or invalid")
    return secret


async def _http(
    base_url: str, timeout: float, trust_env: bool = True
) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        base_url=base_url, timeout=timeout, trust_env=trust_env
    ) as client:
        yield client


def _telegram_bot(client: httpx.AsyncClient, token_file: str) -> TelegramBot:
    return TelegramBot(client, Path(token_file).read_text().strip())


def _uow(session: AsyncSession, signals: BoardSignals | None) -> SqlSupportUnitOfWork:
    return SqlSupportUnitOfWork(session, on_commit=signals.changed if signals else None)


def _replica_url(read_url: str, primary_url: str) -> str:
    replica = read_url.strip()
    primary = primary_url.strip()
    return replica if primary and replica != primary else ""


class Container(containers.DeclarativeContainer):
    config = providers.Configuration()
    cqrs_metrics = providers.Singleton(SupportApplicationMetrics)
    engine = providers.Resource(
        _engine,
        config.support_database_url,
        config.db_pool_size,
        config.db_max_overflow,
        config.db_pool_recycle,
    )
    replica_url = providers.Callable(
        _replica_url, config.support_read_database_url, config.support_database_url
    )
    read_engine = providers.Resource(
        _engine,
        replica_url,
        config.db_pool_size,
        config.db_max_overflow,
        config.db_pool_recycle,
        read_only=True,
    )
    sessionmaker = providers.Resource(
        async_sessionmaker, engine, expire_on_commit=False
    )
    request_session = providers.ContextLocalResource(_session, sessionmaker)

    rabbitmq = providers.Resource(_rabbitmq, config.support_amqp_url)
    outbox_listener = providers.Resource(_outbox_listener, config.support_database_url)
    redis = providers.Resource(_redis, config.support_redis_url)
    board_signals = providers.Resource(_signals, redis, config.support_board_channel)
    intake_redis = providers.Resource(_redis, config.support_redis_url, 2, 3)
    board_listener = providers.Resource(_listen, board_signals)
    telegram_secret = providers.Resource(
        _telegram_secret, config.support_telegram_webhook_secret_file
    )
    audio_storage = providers.Resource(
        configured_audio_storage,
        config.support_audio_s3_endpoint,
        config.support_audio_s3_bucket,
        config.support_audio_s3_access_file,
        config.support_audio_s3_secret_file,
    )
    whisper_http = providers.Resource(_http, config.support_whisper_url, 140)
    intake_telegram_http = providers.Resource(_http, "", 15)
    telegram_http = providers.Resource(_http, "", 15, False)

    telegram_bot = providers.Factory(
        _telegram_bot, telegram_http, config.support_telegram_bot_token_file
    )
    intake_telegram_bot = providers.Factory(
        _telegram_bot, intake_telegram_http, config.support_telegram_bot_token_file
    )

    verify_token = providers.Factory(
        partial,
        verified_user_id,
        public_key=config.support_jwt_public_key,
        public_key_path=config.support_jwt_public_key_path,
        issuer=config.support_jwt_issuer,
    )
    projection = providers.Factory(SqlUserProjection, request_session)
    uow = providers.Factory(_uow, request_session, board_signals)
    tickets = providers.Factory(TicketRepository, request_session)
    ticket_lists = providers.Factory(
        TicketRepository, request_session, list_engine=read_engine
    )
    intakes = providers.Factory(
        SqlSupportIntake,
        request_session,
        audio_storage,
        redis,
        config.support_intake_stream,
    )
    telegram_grants = providers.Factory(SqlTelegramGrants, request_session)
    accept_intake = providers.Factory(
        ObservedHandler,
        providers.Factory(AcceptSupportIntakeCommandHandler, intakes),
        cqrs_metrics,
        kind="command",
    )
    get_intake = providers.Factory(
        ObservedHandler,
        providers.Factory(GetSupportIntakeQueryHandler, intakes),
        cqrs_metrics,
        kind="query",
    )
    issue_telegram_grant = providers.Factory(
        ObservedHandler,
        providers.Factory(IssueTelegramGrantCommandHandler, telegram_grants),
        cqrs_metrics,
        kind="command",
    )
    create_ticket = providers.Factory(
        ObservedHandler,
        providers.Factory(CreateTicketCommandHandler, uow),
        cqrs_metrics,
        kind="command",
    )
    add_message = providers.Factory(
        ObservedHandler,
        providers.Factory(AddTicketMessageCommandHandler, uow),
        cqrs_metrics,
        kind="command",
    )
    change_status = providers.Factory(
        ObservedHandler,
        providers.Factory(ChangeTicketStatusCommandHandler, uow),
        cqrs_metrics,
        kind="command",
    )
    edit_message = providers.Factory(
        ObservedHandler,
        providers.Factory(EditTicketMessageCommandHandler, uow),
        cqrs_metrics,
        kind="command",
    )
    delete_message = providers.Factory(
        ObservedHandler,
        providers.Factory(DeleteTicketMessageCommandHandler, uow),
        cqrs_metrics,
        kind="command",
    )
    get_ticket = providers.Factory(
        ObservedHandler,
        providers.Factory(GetTicketDetailQueryHandler, tickets),
        cqrs_metrics,
        kind="query",
    )
    list_tickets = providers.Factory(
        ObservedHandler,
        providers.Factory(ListTicketsQueryHandler, ticket_lists),
        cqrs_metrics,
        kind="query",
    )
    list_admin_tickets = providers.Factory(
        ObservedHandler,
        providers.Factory(ListAdminTicketsQueryHandler, ticket_lists),
        cqrs_metrics,
        kind="query",
    )


def build_container(settings: Settings) -> Container:
    graph = Container()
    graph.config.from_pydantic(settings)
    return graph
