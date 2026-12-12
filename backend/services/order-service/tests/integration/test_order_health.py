from unittest.mock import Mock

import httpx
import pytest
from dependency_injector import providers
from sqlalchemy.ext.asyncio import AsyncEngine

from core.container import build_container
from hosts.http_api.main import create_app
from settings import settings


@pytest.mark.asyncio(loop_scope="session")
async def test_order_health_distinguishes_liveness_and_postgres_readiness(
    db_engine: AsyncEngine,
) -> None:
    graph = build_container(settings)
    graph.engine.override(providers.Object(db_engine))
    transport = httpx.ASGITransport(app=create_app(graph))

    async with httpx.AsyncClient(
        transport=transport, base_url="http://order"
    ) as client:
        response = await client.get("/health/ready")
        assert response.status_code == 200
        assert response.json() == {
            "status": "ready",
            "checks": {"order-postgres": "healthy"},
        }

        unavailable_engine = Mock(spec=AsyncEngine)
        unavailable_engine.connect.side_effect = OSError("PostgreSQL unavailable")
        graph.engine.override(providers.Object(unavailable_engine))

        response = await client.get("/health/live")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        unavailable_engine.connect.assert_not_called()

        response = await client.get("/health/ready")
        assert response.status_code == 503
        assert response.json() == {
            "status": "unhealthy",
            "checks": {"order-postgres": "unhealthy"},
        }
