from unittest.mock import AsyncMock

import httpx
from dependency_injector import providers
from redis.exceptions import ConnectionError
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from core.container import build_container, resources
from hosts.http_api.main import create_app
from infrastructure.settings import Settings


async def test_health_routes_check_postgresql_and_redis_separately() -> None:
    with (
        PostgresContainer("postgres:18.0", driver="asyncpg") as postgres,
        RedisContainer("redis:8.2-alpine") as redis,
    ):
        graph = build_container(
            Settings(
                support_database_url=postgres.get_connection_url(),
                support_redis_url=(
                    f"redis://{redis.get_container_host_ip()}:"
                    f"{redis.get_exposed_port(redis.port)}/0"
                ),
            )
        )
        async with (
            resources(graph.engine, graph.redis),
            httpx.AsyncClient(
                base_url="http://support",
                transport=httpx.ASGITransport(app=create_app(graph)),
            ) as client,
        ):
            response = await client.get("/health/ready")
            assert response.status_code == 200
            assert response.json() == {
                "status": "healthy",
                "checks": {"support-postgres": "healthy", "support-redis": "healthy"},
            }

            unavailable = AsyncMock()
            unavailable.ping.side_effect = ConnectionError("unavailable")
            with graph.redis.override(providers.Object(unavailable)):
                for route in ("/health/live", "/healthz"):
                    response = await client.get(route)
                    assert response.status_code == 200
                    assert response.json() == {"status": "live"}
                unavailable.ping.assert_not_called()

                response = await client.get("/health/ready")
                assert response.status_code == 503
                assert response.json() == {
                    "status": "unhealthy",
                    "checks": {
                        "support-postgres": "healthy",
                        "support-redis": "unhealthy",
                    },
                }
