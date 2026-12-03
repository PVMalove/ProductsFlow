from kernel_domain.errors import ErrorType

from core.application.commands.change_role import (
    ChangeUserRoleCommand,
    ChangeUserRoleCommandHandler,
)
from core.application.register_user import (
    RegisterUserCommand,
    RegisterUserCommandHandler,
)
from core.domain.role import Role
from core.domain.value_objects.user_id import UserId
from tests.unit.fake_identity_unit_of_work import FakeIdentityUnitOfWork
from tests.unit.fake_password_hasher import FakePasswordHasher
from tests.unit.fake_user_repository import FakeUserRepository


async def _register(repository: FakeUserRepository, email: str) -> UserId:
    result = await RegisterUserCommandHandler(
        FakeIdentityUnitOfWork(repository), FakePasswordHasher()
    ).execute(RegisterUserCommand(email, "password1"))
    return UserId.create(result.value.id)


async def test_change_role_happy_path_delegates_to_the_aggregate_and_persists() -> None:
    repository = FakeUserRepository()
    user_id = await _register(repository, "user@example.com")

    handler = ChangeUserRoleCommandHandler(FakeIdentityUnitOfWork(repository))
    result = await handler.execute(
        ChangeUserRoleCommand(target_user_id=user_id, role=Role.ADMIN)
    )

    assert result.is_ok
    assert result.value.role == Role.ADMIN
    persisted = await repository.get_by_id(user_id)
    assert persisted is not None
    assert persisted.role == Role.ADMIN


async def test_change_role_fails_with_not_found_for_an_unknown_user() -> None:
    repository = FakeUserRepository()

    handler = ChangeUserRoleCommandHandler(FakeIdentityUnitOfWork(repository))
    result = await handler.execute(
        ChangeUserRoleCommand(target_user_id=UserId.new_id(), role=Role.ADMIN)
    )

    assert result.is_err
    assert result.error.type == ErrorType.NOT_FOUND


async def test_change_role_to_the_current_role_fails_and_does_not_persist() -> None:
    repository = FakeUserRepository()
    user_id = await _register(repository, "user@example.com")

    handler = ChangeUserRoleCommandHandler(FakeIdentityUnitOfWork(repository))
    result = await handler.execute(
        ChangeUserRoleCommand(target_user_id=user_id, role=Role.USER)
    )

    assert result.is_err
    assert result.error.type == ErrorType.CONFLICT
