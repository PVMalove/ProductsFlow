import httpx
import pytest
from dependency_injector import providers
from sqlalchemy.ext.asyncio import AsyncEngine

from core.container import Container
from hosts.http_api.main import create_app


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("offline", [False, True])
async def test_readiness(
    catalog_container: Container, db_engine: AsyncEngine, offline: bool
) -> None:
    def unavailable() -> None:
        raise ConnectionError("private details")

    graph = catalog_container
    graph.config.catalog_sqlserver_database_url.override("")
    graph.config.catalog_read_model_database_url.override("configured")
    graph.engine.override(providers.Object(db_engine))
    graph.read_model_engine.override(
        providers.Callable(unavailable) if offline else providers.Object(db_engine)
    )
    transport = httpx.ASGITransport(app=create_app(graph))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://catalog"
    ) as client:
        response = await client.get("/health/ready")
    assert response.status_code == (503 if offline else 200)
    assert response.json() == {
        "status": "unhealthy" if offline else "ready",
        "checks": {
            "postgres-write": "healthy",
            "postgres-readmodel": "unhealthy" if offline else "healthy",
        },
    }
