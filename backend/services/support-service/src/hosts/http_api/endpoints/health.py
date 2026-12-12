import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from core.container import Container, resolve


async def _postgres_ready(graph: Container) -> bool:
    try:
        async with asyncio.timeout(5):
            engine = await resolve(graph.engine)
            if engine is None:
                return False
            async with engine.connect() as connection:
                return await connection.scalar(text("SELECT 1")) == 1
    except SQLAlchemyError, OSError, TimeoutError:
        return False


async def _redis_ready(graph: Container) -> bool:
    try:
        async with asyncio.timeout(5):
            redis = await resolve(graph.redis)
            return redis is not None and bool(await redis.ping())
    except RedisError, OSError, TimeoutError:
        return False


def build_router(graph: Container) -> APIRouter:
    router = APIRouter(tags=["health"])

    @router.get("/health/live")
    @router.get("/healthz", include_in_schema=False)
    async def liveness() -> dict[str, str]:
        return {"status": "live"}

    @router.get("/health/ready")
    async def readiness() -> JSONResponse:
        if graph.config.support_redis_url():
            postgres, redis = await asyncio.gather(
                _postgres_ready(graph), _redis_ready(graph)
            )
            health = {"support-postgres": postgres, "support-redis": redis}
        else:
            health = {"support-postgres": await _postgres_ready(graph)}
        ready = all(health.values())
        return JSONResponse(
            {
                "status": "healthy" if ready else "unhealthy",
                "checks": {
                    name: "healthy" if available else "unhealthy"
                    for name, available in health.items()
                },
            },
            status_code=200 if ready else 503,
        )

    return router
