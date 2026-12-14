import asyncio
import logging
from collections.abc import Awaitable, Callable

from aio_pika.abc import AbstractIncomingMessage
from kernel_platform.owner_barrier import (
    REQUEST_EVENT,
    REQUEST_QUEUE,
    OwnerBarrierProof,
)
from messaging_rabbitmq.consumer import consume
from messaging_rabbitmq.topology import declare_topology
from observability_core.tracing import configure_tracing
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.application.owner_lifecycle import parse_owner_lifecycle
from core.container import (
    Container,
    build_worker_container,
    resolve,
    resources,
)
from hosts.owner_barrier_worker import commit_owner_barrier
from infrastructure.db.owner_read_model import project_owner_read_model
from infrastructure.settings import settings
from infrastructure.sqlserver.owners import apply_owner_event

logger = logging.getLogger(__name__)


async def handle_user_event(
    message: AbstractIncomingMessage,
    session_factory: async_sessionmaker[AsyncSession],
    *,
    sqlserver: bool = False,
) -> None:
    event_type = message.type or message.routing_key or ""
    event = parse_owner_lifecycle(event_type, message.message_id, message.body)
    if sqlserver:
        async with session_factory.begin() as session:
            claimed = await apply_owner_event(session, event, event_type)
    else:
        claimed = await project_owner_read_model(session_factory, event)
    logger.info(
        "catalog-worker: received %s for user %s at outbox version %s (claimed=%s)",
        event_type,
        event.user_id,
        event.version,
        claimed,
    )


def build_user_event_handler(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    sqlserver: bool = False,
) -> Callable[[AbstractIncomingMessage], Awaitable[None]]:
    async def _handler(message: AbstractIncomingMessage) -> None:
        await handle_user_event(message, session_factory, sqlserver=sqlserver)

    return _handler


async def main(container: Container | None = None) -> None:
    """Запускает воркер проекции user-событий catalog (ADR 0010/0011)."""
    configure_tracing("catalog-worker")
    graph = container if container is not None else build_worker_container(settings)
    async with resources(graph.engine, graph.sessionmaker, graph.rabbitmq):
        sqlserver = bool(graph.config.catalog_sqlserver_database_url())
        session_factory = await resolve(graph.sessionmaker)
        connection = await resolve(graph.rabbitmq)

        proof = (
            OwnerBarrierProof.from_file(graph.config.catalog_owner_barrier_key_file())
            if graph.config.catalog_owner_barrier_key_file()
            else None
        )
        if proof is not None:

            async def apply_barrier(message: AbstractIncomingMessage) -> None:
                await commit_owner_barrier(
                    session_factory, proof, message, sqlserver=sqlserver
                )

        channel = await connection.channel()
        queue = await declare_topology(channel, service_name="catalog")
        await consume(
            queue,
            build_user_event_handler(session_factory, sqlserver=sqlserver),
            prefetch_count=1,
        )
        if proof is not None:
            barrier_channel = await connection.channel()
            barriers = await declare_topology(
                barrier_channel,
                service_name="catalog-owner-barrier",
                queue_name=REQUEST_QUEUE,
                routing_keys=(REQUEST_EVENT,),
            )
            await consume(barriers, apply_barrier, prefetch_count=1)
        logger.info("catalog-worker: user-event consumer started")
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
