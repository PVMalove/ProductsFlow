"""Testcontainers fixture for an isolated SQL Server instance."""

import os
import secrets
from collections.abc import Iterator
from dataclasses import dataclass, field

import pytest
from sqlalchemy.engine import URL
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy

MSSQL_IMAGE = "mcr.microsoft.com/mssql/server:2022-CU16-ubuntu-22.04"
MSSQL_PORT = 1433


@dataclass(frozen=True)
class SqlServerTestConnection:
    host: str
    port: int
    password: str = field(repr=False)

    def url(self, database: str = "tempdb") -> URL:
        return URL.create(
            "mssql+aioodbc",
            username="sa",
            password=self.password,
            host=self.host,
            port=self.port,
            database=database,
            query={
                "driver": "ODBC Driver 18 for SQL Server",
                "TrustServerCertificate": "yes",
            },
        )


@pytest.fixture(scope="session")
def sqlserver_connection() -> Iterator[SqlServerTestConnection]:
    password = "Aa7!" + secrets.token_hex(16)
    image = os.getenv("PRODUCTSFLOW_TEST_SQLSERVER_IMAGE", MSSQL_IMAGE)
    with (
        DockerContainer(image)
        .with_env("ACCEPT_EULA", "Y")
        .with_env("MSSQL_SA_PASSWORD", password)
        .with_exposed_ports(MSSQL_PORT)
        .waiting_for(
            LogMessageWaitStrategy(
                "SQL Server is now ready for client connections"
            ).with_startup_timeout(90)
        )
    ) as container:
        yield SqlServerTestConnection(
            container.get_container_host_ip(),
            int(container.get_exposed_port(MSSQL_PORT)),
            password,
        )
