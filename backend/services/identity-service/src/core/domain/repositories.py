from typing import Protocol, runtime_checkable

from core.domain.entities.user import User
from core.domain.value_objects.email import Email
from core.domain.value_objects.user_id import UserId


@runtime_checkable
class UserRepository(Protocol):
    """Контракт персистентности агрегата User доменной модели identity."""

    async def exists_by_email(self, email: Email) -> bool: ...

    async def get_by_email(self, email: Email) -> User | None: ...

    async def get_by_id(self, user_id: UserId) -> User | None: ...

    async def add(self, user: User) -> None: ...

    async def save(self, user: User) -> None: ...
