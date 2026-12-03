"""Преобразует доменную или прочитанную учётную запись в публичный DTO."""

from contracts.user import Role, UserView
from core.application.ports import UserReadModel
from core.domain.entities.user import User


def user_view(user: User | UserReadModel) -> UserView:
    return UserView(
        id=user.id.value,
        email=user.email.value,
        role=Role(user.role.value),
        is_active=user.is_active,
    )
