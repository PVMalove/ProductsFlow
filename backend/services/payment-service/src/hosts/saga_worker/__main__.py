import asyncio
import logging
from functools import partial

from messaging_rabbitmq.commands import consume_command
from messaging_rabbitmq.saga import decode_saga_command
from messaging_rabbitmq.topology import declare_command_topology
from observability_core.tracing import configure_tracing

from core.container import Container, build_container, resolve, resources
from hosts.saga_worker.commands.payment_commands import build_command_handlers
from settings import settings

logger = logging.getLogger(__name__)


async def main(container: Container | None = None) -> None:
    """Запускает обработчики авторизации, списания, сверки и void."""
    graph = container if container is not None else build_container(settings)
    configure_tracing("payment-worker")
    async with resources(graph.psp, graph.engine, graph.sessionmaker, graph.rabbitmq):
        session_factory = await resolve(graph.sessionmaker)
        connection = await resolve(graph.rabbitmq)
        channel = await connection.channel()
        for command_type, handler in build_command_handlers(graph).items():
            queue = await declare_command_topology(channel, command_type)
            await consume_command(
                queue,
                session_factory,
                handler,
                decode=partial(decode_saga_command, expected_type=command_type),
            )
        logger.info("payment-worker: command consumers started")

        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
