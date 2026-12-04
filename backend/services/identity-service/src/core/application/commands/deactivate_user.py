"""Команды и хендлеры активации и деактивации."""

import logging
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from kernel_domain.result import Result

from contracts.user import UserView
from core.application.commands.activate_user import (
    ActivateUserCommand,
    ActivateUserCommandHandler,
)
from core.application.views import user_view
from core.domain.errors import IdentityErrors
from core.domain.unit_of_work import IdentityUnitOfWork
from core.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DeactivateUserCommand:
    target_user_id: UserId
    actor_user_id: UserId
    operation_id: UUID | None = None


class DeactivationRecorder(Protocol):
    async def stage(self, user_id: UUID, operation_id: UUID) -> None: ...


class DeactivateUserCommandHandler:
    def __init__(
        self, uow: IdentityUnitOfWork, recorder: DeactivationRecorder | None = None
    ) -> None:
        self._uow = uow
        self._recorder = recorder

    async def execute(self, command: DeactivateUserCommand) -> Result[UserView]:
        async with self._uow:
            if command.target_user_id == command.actor_user_id:
                logger.warning(
                    "Деактивация отклонена: попытка деактивировать себя user_id=%s",
                    command.actor_user_id.value,
                )
                return Result[UserView].fail(IdentityErrors.cannot_deactivate_self())
            user = await self._uow.users.get_by_id(command.target_user_id)
            if user is None:
                logger.warning(
                    "Деактивация отклонена: пользователь не найден user_id=%s",
                    command.target_user_id.value,
                )
                return Result[UserView].fail(IdentityErrors.user_not_found())
            result = user.deactivate()
            if result.is_err:
                logger.warning(
                    "Деактивация отклонена: user_id=%s code=%s",
                    command.target_user_id.value,
                    result.error.code,
                )
                return Result[UserView].fail(result.error)
            await self._uow.users.save(user)
            if command.operation_id is not None:
                if self._recorder is None:
                    raise RuntimeError("Deactivation operation recorder is unavailable")
                await self._recorder.stage(user.id.value, command.operation_id)
            await self._uow.commit()
            logger.info(
                "Пользователь деактивирован: user_id=%s actor_id=%s",
                command.target_user_id.value,
                command.actor_user_id.value,
            )
            return Result[UserView].ok(user_view(user))


__all__ = [
    "ActivateUserCommand",
    "ActivateUserCommandHandler",
    "DeactivateUserCommand",
    "DeactivateUserCommandHandler",
]
