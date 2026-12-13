"""Compose the test PSP only for an explicitly non-production environment."""

from core.domain.psp_client import PspClient
from infrastructure.psp.mock_psp_adapter import MockPspAdapter


def build_psp_client(app_env: str) -> PspClient:
    environment = app_env.strip().casefold()
    if environment in {"", "prod", "production"}:
        raise RuntimeError(
            "MockPspAdapter требует явно заданный непроизводственный APP_ENV"
        )
    return MockPspAdapter()
