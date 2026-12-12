"""Runtime boundary for the deterministic test PSP."""

import pytest

from infrastructure.psp.factory import build_psp_client
from infrastructure.psp.mock_psp_adapter import MockPspAdapter


def test_build_psp_client_returns_mock_adapter_outside_prod() -> None:
    client = build_psp_client("dev")

    assert isinstance(client, MockPspAdapter)


@pytest.mark.parametrize(
    "environment", ["", " ", "prod", "PROD", "Production", " prod "]
)
def test_build_psp_client_requires_explicit_non_production(environment: str) -> None:
    with pytest.raises(RuntimeError, match="MockPspAdapter"):
        build_psp_client(environment)
