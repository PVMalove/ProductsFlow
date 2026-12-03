"""Команда и handler change-user-role."""

import logging
from dataclasses import dataclass

from kernel_domain.result import Result

from core.domain.entities.user import User
from core.domain.errors import IdentityErrors
from core.domain.role import Role
from core.domain.unit_of_work import IdentityUnitOfWork
from core.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ChangeUserRoleCommand:
    """DTO для смены роли пользователя."""

    target_user_id: UserId
    role: Role


class ChangeUserRoleCommandHandler:
    """Меняет роль учётной записи и сохраняет агрегат."""

    def __init__(self, uow: IdentityUnitOfWork) -> None:
        self._uow = uow

    async def execute(self, command: ChangeUserRoleCommand) -> Result[User]:
        async with self._uow:
            user = await self._uow.users.get_by_id(command.target_user_id)
            if user is None:
                logger.warning(
                    "Смена роли отклонена: пользователь не найден user_id=%s",
                    command.target_user_id.value,
                )
                return Result[User].fail(IdentityErrors.user_not_found())
            result = user.change_role(command.role)
            if result.is_err:
                logger.warning(
                    "Смена роли отклонена: user_id=%s code=%s",
                    command.target_user_id.value,
                    result.error.code,
                )
                return Result[User].fail(result.error)
            await self._uow.users.save(user)
            await self._uow.commit()
            logger.info(
                "Роль пользователя изменена: user_id=%s role=%s",
                command.target_user_id.value,
                command.role,
            )
            return Result[User].ok(user)
