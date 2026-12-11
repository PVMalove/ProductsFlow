import os
import socket

import pytest

from test_support.sqlserver import SqlServerTestConnection


def test_sqlserver_fixture_uses_async_driver_and_hides_password() -> None:
    connection = SqlServerTestConnection("127.0.0.1", 1433, "test-password")
    url = connection.url()

    assert url.drivername == "mssql+aioodbc"
    assert url.database == "tempdb"
    assert url.query["driver"] == "ODBC Driver 18 for SQL Server"
    assert connection.password not in repr(connection)
    assert connection.password not in str(url)


@pytest.mark.skipif(
    not os.getenv("PRODUCTSFLOW_TEST_SQLSERVER_IMAGE"),
    reason="An explicit SQL Server image is required for the fixture smoke test",
)
def test_sqlserver_fixture_starts_an_isolated_container(
    sqlserver_connection: SqlServerTestConnection,
) -> None:
    with socket.create_connection(
        (sqlserver_connection.host, sqlserver_connection.port), timeout=5
    ):
        assert sqlserver_connection.url().port == sqlserver_connection.port
