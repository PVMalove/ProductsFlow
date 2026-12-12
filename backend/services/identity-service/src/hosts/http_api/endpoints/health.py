import asyncio

from fastapi import APIRouter, Response
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from core.container import Container, resolve


def build_router(graph: Container) -> APIRouter:
    router = APIRouter(tags=["health"])

    @router.get("/health/live")
    async def liveness() -> dict[str, str]:
        return {"status": "live"}

    @router.get("/health/ready", response_model=None)
    async def readiness() -> dict[str, str] | Response:
        try:
            async with asyncio.timeout(5):
                engine = await resolve(graph.engine)
                async with engine.connect() as connection:
                    await connection.execute(text("SELECT 1"))
        except SQLAlchemyError, OSError, TimeoutError:
            return Response(status_code=503)
        return {"status": "ready"}

    return router
