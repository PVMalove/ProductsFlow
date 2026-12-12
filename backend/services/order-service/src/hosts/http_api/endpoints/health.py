import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from core.container import Container, resolve


def build_router(graph: Container) -> APIRouter:
    router = APIRouter(tags=["health"])

    @router.get("/health/live")
    async def liveness() -> dict[str, str]:
        return {"status": "ok"}

    @router.get(
        "/health/ready", responses={503: {"description": "PostgreSQL unavailable"}}
    )
    async def readiness() -> JSONResponse:
        try:
            async with asyncio.timeout(2):
                engine = await resolve(graph.engine)
                async with engine.connect() as connection:
                    ready = await connection.scalar(text("SELECT 1")) == 1
        except SQLAlchemyError, OSError, TimeoutError:
            ready = False

        return JSONResponse(
            {
                "status": "ready" if ready else "unhealthy",
                "checks": {"order-postgres": "healthy" if ready else "unhealthy"},
            },
            status_code=200 if ready else 503,
        )

    return router
