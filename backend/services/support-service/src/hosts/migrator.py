import argparse
import asyncio
import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from core.container import Container, build_container, resolve, resources
from infrastructure.settings import settings

logger = logging.getLogger(__name__)


async def check_database_connectivity(engine: AsyncEngine) -> None:
    """Проверяет, что БД принимает соединения; при отказе поднимает исключение.

    Выполняется после `alembic upgrade head` как последний шаг
    support-bootstrap (ADR 0001) — у support нет этапа bucket-ensure или сида.
    """
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def check_configured_database(container: Container | None = None) -> None:
    graph = container if container is not None else build_container(settings)
    async with resources(graph.engine):
        engine = await resolve(graph.engine)
        if engine is None:
            raise RuntimeError("SUPPORT_DATABASE_URL must be configured")
        await check_database_connectivity(engine)
    logger.info("support-bootstrap: database connectivity verified")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Migrate Support and check its database"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--migrate-only", action="store_true")
    mode.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    if not settings.support_database_url:
        raise RuntimeError("SUPPORT_DATABASE_URL must be configured")
    if not args.check_only:
        alembic_ini = (
            Path(__file__).resolve().parents[1] / "infrastructure/db/alembic.ini"
        )
        command.upgrade(Config(str(alembic_ini)), "head")
    if not args.migrate_only:
        asyncio.run(check_configured_database())


if __name__ == "__main__":
    main()
