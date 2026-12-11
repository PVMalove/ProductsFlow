import pytest

from core.container import Container, build_container
from settings import settings


@pytest.fixture
def payment_graph() -> Container:
    return build_container(settings)
