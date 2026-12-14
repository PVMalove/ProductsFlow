import asyncio
import os

import pytest
from sqlalchemy import text

from infrastructure.settings import Settings
from infrastructure.sqlserver.engine import build_sqlserver_engine
from infrastructure.sqlserver.migrations import migrate_catalog


async def test_sqlserver_migration_serializes_parallel_startup() -> None:
    dsn = os.getenv("PRODUCTSFLOW_TEST_CATALOG_SQLSERVER_MIGRATION_DSN")
    if not dsn:
        pytest.skip("A dedicated SQL Server Catalog database is required")
    pytest.importorskip("aioodbc")
    engine = build_sqlserver_engine(
        Settings.model_validate({"catalog_sqlserver_database_url": dsn})
    )
    try:
        await asyncio.gather(migrate_catalog(engine), migrate_catalog(engine))
        async with engine.connect() as connection:
            versions = (
                await connection.scalars(
                    text("SELECT MigrationId FROM dbo.__EFMigrationsHistory ORDER BY 1")
                )
            ).all()
            assert {
                "20261124154702_InitialCatalogSqlServer",
                "20261124154804_CatalogOutboxLease",
                "20261124170720_CatalogTenantIsolation",
                "20261130094500_CatalogOutboxRetentionIndexes",
            } <= set(versions)
            await connection.execute(
                text("SELECT TOP (0) tenant_id, price FROM dbo.products")
            )
            await connection.execute(
                text(
                    "SELECT TOP (0) lease_id, next_attempt_at FROM dbo.outbox_messages"
                )
            )
    finally:
        await engine.dispose()
