"""Publish Catalog outbox records from the deployed C# SQL Server schema."""

import asyncio

from observability_core.tracing import configure_tracing
from persistence_sqlserver.messaging import (
    SqlServerLeasedOutbox,
    SqlServerOutboxRetentionPruner,
)
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import create_async_engine

from core.container import build_container, resolve, resources
from hosts.outbox_worker import serve_outbox
from infrastructure.settings import Settings, settings


async def main(options: Settings = settings) -> None:
    configure_tracing("catalog-sqlserver-outbox-worker")
    if not options.catalog_sqlserver_database_url:
        raise ValueError("CATALOG_SQLSERVER_DATABASE_URL is required")
    graph = build_container(options)
    try:
        url = make_url(options.catalog_sqlserver_database_url.get_secret_value())
    except ArgumentError, ValueError:
        raise ValueError("Invalid Catalog SQL Server database URL") from None
    if url.drivername != "mssql+aioodbc":
        raise ValueError("Catalog SQL Server outbox requires mssql+aioodbc")

    engine = create_async_engine(
        url,
        pool_size=options.db_pool_size,
        max_overflow=options.db_max_overflow,
        pool_recycle=options.db_pool_recycle,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"timeout": 5},
    )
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
