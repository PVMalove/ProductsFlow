import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from aio_pika import ExchangeType
from aio_pika.abc import AbstractConnection, AbstractIncomingMessage
from dependency_injector import providers
from kernel_platform.outbox.publisher import LeasedOutboxPublisher
from kernel_platform.outbox.settings import (
    DEFAULT_BATCH_SIZE,
    DEFAULT_PUBLISH_TIMEOUT_SECONDS,
    EVENTS_EXCHANGE_NAME,
    OutboxRetentionOptions,
)
from messaging_rabbitmq.consumer import consume
from messaging_rabbitmq.outbox import RabbitMqOutboxTransport
from messaging_rabbitmq.topology import declare_topology
from observability_core.metrics import configure_metrics
from observability_core.outbox_retention import OutboxRetentionCleanup
from observability_core.tracing import configure_tracing
from persistence_postgres.outbox.leased import (
    PostgresLeasedOutbox,
    PostgresOutboxRetentionPruner,
)
from persistence_postgres.outbox.listener import OutboxListener
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from core.application.commands import (
    ProcessUserDeletionCommand,
    ProcessUserDeletionCommandHandler,
)
from core.container import Container, build_container, resolve, resources
from infrastructure.board_signals import BoardSignals
from infrastructure.db.intakes import create_ready_ticket
from infrastructure.db.unit_of_work import SqlSupportUnitOfWork
from infrastructure.db.user_projection import upsert_user_projection
from infrastructure.settings import settings
from infrastructure.worker_metrics import record_outbox

logger = logging.getLogger(__name__)

USER_DELETED_EVENT = "user.deleted.v1"
SUPPORTED_USER_EVENT_TYPES = frozenset(
    {
        "user.registered.v1",
        "user.activated.v1",
        "user.deactivated.v1",
        "user.role_changed.v1",
        USER_DELETED_EVENT,
    }
)


@dataclass(frozen=True)
class UserEventSnapshot:
    user_id: uuid.UUID
    role: str | None
    is_active: bool | None
    deleted: bool | None


@dataclass(frozen=True)
class DeletedUserEvent:
    user_id: uuid.UUID


def _event_type(message: AbstractIncomingMessage) -> str:
    event_type = message.type or message.routing_key
    if event_type not in SUPPORTED_USER_EVENT_TYPES:
        raise ValueError(f"Unsupported user event type: {event_type!r}")
    return event_type


def _message_id(message: AbstractIncomingMessage) -> int:
    raw_message_id = message.message_id
    try:
        message_id = int(raw_message_id) if raw_message_id is not None else 0
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid outbox message id: {raw_message_id!r}") from exc
    if message_id <= 0:
        raise ValueError(f"Invalid outbox message id: {raw_message_id!r}")
    return message_id


def _user_id_from_payload(payload: dict[str, object]) -> uuid.UUID:
    raw_user_id = payload.get("user_id", payload.get("id"))
    try:
        return uuid.UUID(str(raw_user_id))
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"Invalid user id: {raw_user_id!r}") from exc


def _parse_deleted_user_event(message: AbstractIncomingMessage) -> DeletedUserEvent:
    payload = _decode_payload(message.body)
    return DeletedUserEvent(_user_id_from_payload(payload))


def _decode_payload(body: bytes) -> dict[str, object]:
    try:
        payload: object = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("User event payload is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("User event payload must be a JSON object")
    return payload


def _parse_user_event_snapshot(event_type: str, body: bytes) -> UserEventSnapshot:
    payload = _decode_payload(body)
    user_id = _user_id_from_payload(payload)

    role = payload.get("role", payload.get("new_role"))
    if role is not None and (not isinstance(role, str) or not role):
        raise ValueError("User event role must be a non-empty string")

    is_active = payload.get("is_active")
    if is_active is not None and not isinstance(is_active, bool):
        raise ValueError("User event is_active must be boolean")

    deleted: bool | None = None
    if event_type == "user.registered.v1":
        role = "user" if role is None else role
        is_active = True if is_active is None else is_active
        deleted = False
    elif event_type == "user.activated.v1":
        is_active = True
    elif event_type == "user.deactivated.v1":
        is_active = False
    elif event_type == "user.role_changed.v1" and role is None:
        raise ValueError("Role-changed event must contain role")
    elif event_type == USER_DELETED_EVENT:
        is_active = False
        deleted = True

    return UserEventSnapshot(user_id, role, is_active, deleted)


async def _apply_projection(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    event_type: str,
    message_id: int,
    body: bytes,
) -> UserEventSnapshot:
    """Идемпотентный, упорядоченный upsert проекции (ADR 0012) — безопасен к
    повторам сам по себе через `last_applied_outbox_id`, независимо от
    message-id inbox, который защищает анонимизацию тикетов ниже."""
    snapshot = _parse_user_event_snapshot(event_type, body)
    async with session_factory() as session:
        await upsert_user_projection(
            session,
            user_id=snapshot.user_id,
            role=snapshot.role,
            is_active=snapshot.is_active,
            deleted=snapshot.deleted,
            last_applied_outbox_id=message_id,
            commit=True,
        )
    return snapshot


async def handle_user_event(
    message: AbstractIncomingMessage,
    session_factory: async_sessionmaker[AsyncSession],
    *,
    board_signals: BoardSignals | None = None,
) -> None:
    """Применяет одно событие пользователя identity к локальной проекции и,
    для удаления, дополнительно анонимизирует тикеты вызывающего через уже
    существующий message-id inbox (ADR 0012)."""
    event_type = _event_type(message)
    message_id = _message_id(message)

    snapshot = await _apply_projection(
        session_factory, event_type=event_type, message_id=message_id, body=message.body
    )
    logger.info(
        "support-worker: applied %s for user %s at outbox version %s",
        event_type,
        snapshot.user_id,
        message_id,
    )

    if event_type != USER_DELETED_EVENT:
        return

    async with session_factory() as session:
        processed = await ProcessUserDeletionCommandHandler(
            SqlSupportUnitOfWork(session)
        ).execute(
            ProcessUserDeletionCommand(message_id=message_id, user_id=snapshot.user_id)
        )
    if processed and board_signals is not None:
        await board_signals.changed()
    logger.info(
        "support-worker: %s ticket anonymization for user %s (message %s)",
        "applied" if processed else "skipped duplicate",
        snapshot.user_id,
        message_id,
    )


def build_user_event_handler(
    session_factory: async_sessionmaker[AsyncSession],
    board_signals: BoardSignals | None = None,
) -> Callable[[AbstractIncomingMessage], Awaitable[None]]:
    async def _handler(message: AbstractIncomingMessage) -> None:
        await handle_user_event(message, session_factory, board_signals=board_signals)

    return _handler


async def build_ticket_event_publisher(
    connection: AbstractConnection,
    engine: AsyncEngine,
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    timeout: float = DEFAULT_PUBLISH_TIMEOUT_SECONDS,
) -> LeasedOutboxPublisher:
    channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
    exchange = await channel.declare_exchange(
        EVENTS_EXCHANGE_NAME, ExchangeType.TOPIC, durable=True
    )
    return LeasedOutboxPublisher(
        PostgresLeasedOutbox(engine),
        RabbitMqOutboxTransport(exchange, timeout_seconds=timeout),
        publish_timeout=timeout,
        batch_size=batch_size,
        record_batch=record_outbox,
    )


async def _relay_ticket_events(
    publisher: LeasedOutboxPublisher,
    listener: OutboxListener,
    interval: float,
) -> None:
    while True:
        try:
            if not await publisher.run_once():
                await listener.wait_for_wakeup(interval)
        except Exception:
            logger.exception("Support outbox cycle failed")
            await asyncio.sleep(interval)


async def _run_ready_intakes(
    sessions: async_sessionmaker[AsyncSession], board: BoardSignals | None
) -> None:
    while True:
        try:
            created = await create_ready_ticket(sessions)
            if created is None:
                await asyncio.sleep(0.5)
            elif created and board is not None:
                await board.changed()
        except SQLAlchemyError as error:
            logger.warning(
                "Support ready-intake worker retry (%s)", type(error).__name__
            )
            await asyncio.sleep(1)


async def main(container: Container | None = None) -> None:
    """Запускает консьюмер проекции user-событий и удаления Support."""
    graph = container if container is not None else build_container(settings)
    configure_tracing("support-worker")
    configure_metrics("support-worker")
    if not graph.config.support_database_url():
        raise RuntimeError("SUPPORT_DATABASE_URL must be configured")
    group: list[providers.BaseResource] = [
        graph.engine,
        graph.sessionmaker,
        graph.rabbitmq,
        graph.redis,
        graph.board_signals,
    ]
    outbox_enabled = graph.config.support_outbox_enabled()
    if outbox_enabled:
        group.append(graph.outbox_listener)
    async with resources(*group):
        connection = await resolve(graph.rabbitmq)
        session_factory = await resolve(graph.sessionmaker)
        board_signals = await resolve(graph.board_signals)
        channel = await connection.channel()
        queue = await declare_topology(channel, service_name="support-service")
        await consume(
            queue,
            build_user_event_handler(session_factory, board_signals),
            prefetch_count=1,
        )
        logger.info("support-worker: user-event consumer started")
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(_run_ready_intakes(session_factory, board_signals))
            if outbox_enabled:
                engine = await resolve(graph.engine)
                if engine is None:
                    raise RuntimeError("Support outbox requires a configured database")
                listener = await resolve(graph.outbox_listener)
                retention = OutboxRetentionOptions(
                    **graph.config.support_outbox_retention()
                )
                if retention.enabled:
                    pruner = PostgresOutboxRetentionPruner(
                        engine, target_name="support.outbox_messages"
                    )
                    cleanup = OutboxRetentionCleanup([pruner], retention)
                    tasks.create_task(cleanup.run())
                for _ in range(graph.config.support_outbox_workers()):
                    publisher = await build_ticket_event_publisher(
                        connection,
                        engine,
                        batch_size=graph.config.support_outbox_batch_size(),
                        timeout=graph.config.support_outbox_publish_timeout_seconds(),
                    )
                    tasks.create_task(
                        _relay_ticket_events(
                            publisher,
                            listener,
                            graph.config.support_outbox_poll_interval_seconds(),
                        )
                    )


if __name__ == "__main__":
    asyncio.run(main())
