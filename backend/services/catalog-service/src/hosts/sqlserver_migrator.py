"""Apply the SQL Server Catalog writer schema to the configured database."""

import asyncio

from observability.formatters import configure_logging

from infrastructure.settings import Settings, settings
from infrastructure.sqlserver.engine import build_sqlserver_engine
from infrastructure.sqlserver.migrations import migrate_catalog


async def main(options: Settings = settings) -> None:
    configure_logging(options.app_env, "catalog-sqlserver-migrator")
    engine = build_sqlserver_engine(options)
    try:
        await migrate_catalog(engine)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
