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
    """Проверяет, что БД принимает соединения; при отказе поднимает исключение.

    Выполняется после `alembic upgrade head` как последний шаг
    order-bootstrap (ADR 0001) — сида нет: order-service не сидирует
    демо-данные (issue #369)."""
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def verify_database() -> None:
    engine = build_engine(settings.order_database_url)
    try:
        await check_database_connectivity(engine)
    finally:
        await engine.dispose()
    logger.info("order-bootstrap: database connectivity verified")


def main() -> None:
    """Применяет миграции Order и проверяет доступность БД."""
    if not settings.order_database_url:
        raise RuntimeError("ORDER_DATABASE_URL must be configured")
    alembic_ini = Path(__file__).resolve().parents[1] / "infrastructure/db/alembic.ini"
    command.upgrade(Config(str(alembic_ini)), "head")
    asyncio.run(verify_database())


if __name__ == "__main__":
    main()
