"""Adapter совместимости для до-CQRS пути импорта register-user."""

from core.application.commands.register_user import (
    RegisterUserCommand,
    RegisterUserCommandHandler,
)

__all__ = ["RegisterUserCommand", "RegisterUserCommandHandler"]
