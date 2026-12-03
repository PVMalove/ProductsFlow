"""Команда и handler register-user."""

import logging
from dataclasses import dataclass

from kernel_domain.errors import Error, ErrorList
from kernel_domain.result import Result

from contracts.user import UserView
from core.application.ports import PasswordHasher
from core.application.views import user_view
from core.domain.entities.user import User
from core.domain.errors import IdentityErrors
from core.domain.unit_of_work import IdentityUnitOfWork
from core.domain.value_objects.email import Email
from core.domain.value_objects.raw_password import RawPassword

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RegisterUserCommand:
    """DTO для регистрации нового пользователя."""

    email: str
    password: str


class RegisterUserCommandHandler:
    """
    Business Logic Summary

    Context & Purpose: Регистрация новой учетной записи пользователя.
    Validations: Уникальность email, требования к сложности пароля.
    Side Effects: В репозитории создается новый пользователь с хешированным паролем.
    """

    def __init__(
        self, uow: IdentityUnitOfWork, password_hasher: PasswordHasher
    ) -> None:
        self._uow = uow
        self._password_hasher = password_hasher

    async def execute(self, command: RegisterUserCommand) -> Result[UserView]:
        async with self._uow:
            email_result = Email.create(command.email)
            password_result = RawPassword.create(command.password)

            validation_errors: list[Error] = []
            if email_result.is_err:
                validation_errors.append(email_result.error)
            if password_result.is_err:
                validation_errors.append(password_result.error)
            if validation_errors:
                return Result[UserView].fail(ErrorList.of(validation_errors))

            email = email_result.value
            password = password_result.value
            if await self._uow.users.exists_by_email(email):
                logger.warning("Регистрация отклонена: email уже зарегистрирован")
                return Result[UserView].fail(IdentityErrors.email_already_registered())

            result = User.register(email, self._password_hasher.hash(password.value))
            if result.is_err:
                return Result[UserView].fail(result.error)
            await self._uow.users.add(result.value)
            await self._uow.commit()
            logger.info(
                "Пользователь зарегистрирован: user_id=%s", result.value.id.value
            )
            return Result[UserView].ok(user_view(result.value))
