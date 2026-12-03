import asyncio
import logging

import aio_pika
from kernel_platform.commands import consume_command
from kernel_platform.topology import declare_command_topology
from observability.tracing import configure_tracing
from sqlalchemy.ext.asyncio import async_sessionmaker

from hosts.saga_worker.commands.payment_commands import COMMAND_HANDLERS
from infrastructure.db.engine import build_engine
from infrastructure.psp.factory import build_psp_client
from settings import settings

logger = logging.getLogger(__name__)


async def main() -> None:
    """Запускает обработчики авторизации, списания, сверки и void."""
    configure_tracing("payment-worker")
    # Fail-fast под APP_ENV=prod (issue #368, архитектурный бриф D5) — тот же
    # гейт, что payment-api's lifespan, теперь и для воркера.
    build_psp_client(settings)
    engine = build_engine(settings.payment_database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with await aio_pika.connect_robust(
            settings.payment_amqp_url
        ) as connection:
            channel = await connection.channel()
            for command_type, handler in COMMAND_HANDLERS.items():
                queue = await declare_command_topology(channel, command_type)
                await consume_command(queue, session_factory, handler)
            logger.info("payment-worker: command consumers started")

            await asyncio.Future()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
