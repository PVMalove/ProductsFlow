"""Публичный command-side интерфейс для application use case'ов identity."""

from core.application.commands.activate_user import (
    ActivateUserCommand,
    ActivateUserCommandHandler,
)
from core.application.commands.change_password import (
    ChangePasswordCommand,
    ChangePasswordCommandHandler,
)
from core.application.commands.change_role import (
    ChangeUserRoleCommand,
    ChangeUserRoleCommandHandler,
)
from core.application.commands.deactivate_user import (
    DeactivateUserCommand,
    DeactivateUserCommandHandler,
)
from core.application.commands.delete_account import (
    DeleteAccountCommand,
    DeleteAccountCommandHandler,
)
from core.application.commands.login import LoginCommand, LoginCommandHandler
from core.application.commands.register_user import (
    RegisterUserCommand,
    RegisterUserCommandHandler,
)

__all__ = [
    "ActivateUserCommand",
    "ActivateUserCommandHandler",
    "ChangePasswordCommand",
    "ChangePasswordCommandHandler",
    "ChangeUserRoleCommand",
    "ChangeUserRoleCommandHandler",
    "DeactivateUserCommand",
    "DeactivateUserCommandHandler",
    "DeleteAccountCommand",
    "DeleteAccountCommandHandler",
    "LoginCommand",
    "LoginCommandHandler",
    "RegisterUserCommand",
    "RegisterUserCommandHandler",
]
