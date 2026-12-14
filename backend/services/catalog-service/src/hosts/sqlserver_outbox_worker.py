"""Publish Catalog outbox records from the deployed C# SQL Server schema."""

import asyncio

from observability_core.tracing import configure_tracing
from persistence_sqlserver.messaging import (
    SqlServerLeasedOutbox,
    SqlServerOutboxRetentionPruner,
)
from sqlalchemy import text

from core.container import build_container, resolve, resources
from hosts.outbox_worker import serve_outbox
from infrastructure.settings import Settings, settings
from infrastructure.sqlserver.engine import build_sqlserver_engine


async def main(options: Settings = settings) -> None:
    configure_tracing("catalog-sqlserver-outbox-worker")
    graph = build_container(options)
    engine = build_sqlserver_engine(options)
    try:
        async with engine.connect() as database:
            await database.execute(
                text("SELECT TOP (0) id, lease_id FROM dbo.outbox_messages")
            )
        async with resources(graph.rabbitmq):
            await serve_outbox(
                graph,
                await resolve(graph.rabbitmq),
                SqlServerLeasedOutbox(engine),
                SqlServerOutboxRetentionPruner(engine),
                asyncio.sleep,
            )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
