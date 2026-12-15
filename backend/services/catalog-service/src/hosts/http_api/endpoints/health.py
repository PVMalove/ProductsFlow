import asyncio

from asyncpg import PostgresError
from dependency_injector import providers
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from core.container import Container, resolve


async def _probe(provider: providers.Provider[AsyncEngine]) -> str:
    try:
        async with asyncio.timeout(5):
            engine = await resolve(provider)
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
    except SQLAlchemyError, PostgresError, OSError, TimeoutError:
        return "unhealthy"
    return "healthy"


def build_router(graph: Container) -> APIRouter:
    router = APIRouter(tags=["health"])
    write = (
        "sqlserver-write"
        if graph.config.catalog_sqlserver_database_url()
        else "postgres-write"
    )
    databases = {write: graph.engine}
    if graph.config.catalog_read_model_database_url():
        databases["postgres-readmodel"] = graph.read_model_engine

    @router.get("/health/live")
    async def liveness() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/health/ready")
    async def readiness() -> JSONResponse:
        results = await asyncio.gather(*(_probe(db) for db in databases.values()))
        healthy = all(result == "healthy" for result in results)
        return JSONResponse(
            {
                "status": "ready" if healthy else "unhealthy",
                "checks": dict(zip(databases, results, strict=True)),
            },
            status_code=200 if healthy else 503,
        )

    return router
