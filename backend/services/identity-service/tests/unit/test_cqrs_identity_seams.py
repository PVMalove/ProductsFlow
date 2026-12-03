from core.application.commands.activate_user import (
    ActivateUserCommand,
    ActivateUserCommandHandler,
)
from core.application.ports import UserReadModel
from core.application.queries.get_user import GetUserQuery, GetUserQueryHandler
from core.application.register_user import (
    RegisterUserCommand,
    RegisterUserCommandHandler,
)
from core.domain.value_objects.user_id import UserId
from tests.unit.fake_identity_unit_of_work import FakeIdentityUnitOfWork
from tests.unit.fake_password_hasher import FakePasswordHasher
from tests.unit.fake_user_repository import FakeUserRepository


class ReadOnlyUserProjection:
    def __init__(self, repository: FakeUserRepository) -> None:
        self._repository = repository

    async def get_by_id(self, user_id: UserId) -> UserReadModel | None:
        user = await self._repository.get_by_id(user_id)
        return (
            None
            if user is None
            else UserReadModel(
                id=user.id, email=user.email, role=user.role, is_active=user.is_active
            )
        )


async def test_get_user_query_reads_through_a_read_handler() -> None:
    repository = FakeUserRepository()
    handler = RegisterUserCommandHandler(
        FakeIdentityUnitOfWork(repository), FakePasswordHasher()
    )
    registered = await handler.execute(
        RegisterUserCommand("user@example.com", "password1")
    )

    result = await GetUserQueryHandler(ReadOnlyUserProjection(repository)).execute(
        GetUserQuery(UserId.create(registered.value.id))
    )

    assert result.is_ok
    assert result.value.id.value == registered.value.id
    assert result.value.is_active is True


async def test_get_user_query_returns_not_found_without_mutating_the_repository() -> (
    None
):
    repository = FakeUserRepository()

    result = await GetUserQueryHandler(ReadOnlyUserProjection(repository)).execute(
        GetUserQuery(UserId.new_id())
    )

    assert result.is_err
    assert result.error.code == "user_not_found"
    assert repository.users == {}


async def test_activate_user_command_persists_the_aggregate_and_domain_event() -> None:
    repository = FakeUserRepository()
    register_handler = RegisterUserCommandHandler(
        FakeIdentityUnitOfWork(repository), FakePasswordHasher()
    )
    await register_handler.execute(RegisterUserCommand("user@example.com", "password1"))
    user = repository.users["user@example.com"]
    user.pull_events()
    user.is_active = False

    handler = ActivateUserCommandHandler(FakeIdentityUnitOfWork(repository))
    result = await handler.execute(ActivateUserCommand(target_user_id=user.id))

    assert result.is_ok
    assert result.value.is_active is True
    assert await repository.get_by_id(user.id) is user
    assert user.is_active is True
    assert user.pull_events()[0].__class__.__name__ == "Activated"
