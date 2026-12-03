import asyncio
import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from infrastructure.db.engine import build_engine
from settings import settings

logger = logging.getLogger(__name__)


async def check_database_connectivity(engine: AsyncEngine) -> None:
    """Проверяет доступность PostgreSQL после миграций."""
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def verify_database() -> None:
    engine = build_engine(settings.inventory_database_url)
    try:
        await check_database_connectivity(engine)
    finally:
        await engine.dispose()
    logger.info("inventory-bootstrap: database connectivity verified")


def main() -> None:
    """Применяет миграции Inventory и проверяет доступность БД."""
    if not settings.inventory_database_url:
        raise RuntimeError("INVENTORY_DATABASE_URL must be configured")
    alembic_ini = Path(__file__).resolve().parents[1] / "infrastructure/db/alembic.ini"
    command.upgrade(Config(str(alembic_ini)), "head")
    asyncio.run(verify_database())


if __name__ == "__main__":
    main()
