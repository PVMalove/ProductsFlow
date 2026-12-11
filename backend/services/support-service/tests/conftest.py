from collections.abc import Callable
from uuid import UUID

import pytest
from dependency_injector import providers
from kernel_platform.security import Actor

from core.application.ports import UserProjectionSnapshot
from core.container import Container, build_container
from infrastructure.settings import settings


@pytest.fixture
def authenticated_graph() -> Callable[[Actor], Container]:
    def configure(actor: Actor) -> Container:
        class Projection:
            async def get(self, user_id: UUID) -> UserProjectionSnapshot:
                assert user_id == actor.id
                return UserProjectionSnapshot(user_id, actor.role.value, True, False, 1)

        graph = build_container(settings)
        graph.verify_token.override(providers.Object(lambda _: actor.id))
        graph.projection.override(providers.Object(Projection()))
        return graph

    return configure
