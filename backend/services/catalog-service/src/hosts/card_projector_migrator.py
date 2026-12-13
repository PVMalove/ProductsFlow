"""Apply Python's Alembic history to a new Catalog read database."""

import asyncio
from pathlib import Path

from alembic import command
from alembic.config import Config
from observability.formatters import configure_logging
from sqlalchemy.engine import Connection

from infrastructure.read_model.routing import card_shard_router
from infrastructure.settings import Settings, settings


def card_migration_config(connection: Connection) -> Config:
    config = Config()
    root = Path(__file__).resolve().parents[1]
    config.set_main_option(
        "script_location", str(root / "infrastructure/read_model/alembic")
    )
    config.attributes["connection"] = connection
    return config


async def main(options: Settings = settings) -> None:
    configure_logging(options.app_env, "catalog-card-migrator")
    async with card_shard_router(options) as router:
        for engine in router.primaries():
            async with engine.begin() as connection:
                await connection.run_sync(
                    lambda conn: command.upgrade(card_migration_config(conn), "head")
                )


if __name__ == "__main__":
    asyncio.run(main())
