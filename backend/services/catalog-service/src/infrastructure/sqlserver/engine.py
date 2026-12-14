from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from infrastructure.settings import Settings


def build_sqlserver_engine(options: Settings) -> AsyncEngine:
    if not options.catalog_sqlserver_database_url:
        raise ValueError("CATALOG_SQLSERVER_DATABASE_URL is required")
    try:
        url = make_url(options.catalog_sqlserver_database_url.get_secret_value())
    except ArgumentError, ValueError:
        raise ValueError("Invalid Catalog SQL Server database URL") from None
    if url.drivername != "mssql+aioodbc":
        raise ValueError("Catalog SQL Server requires mssql+aioodbc")
    return create_async_engine(
        url,
        pool_size=options.db_pool_size,
        max_overflow=options.db_max_overflow,
        pool_recycle=options.db_pool_recycle,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"timeout": 5},
    )
