from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from infrastructure.settings import settings


def build_engine(database_url: str, *, read_only: bool = False) -> AsyncEngine:
    return create_async_engine(
        database_url,
        connect_args={"server_settings": {"default_transaction_read_only": "on"}}
        if read_only
        else {},
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_recycle=settings.db_pool_recycle,
    )
