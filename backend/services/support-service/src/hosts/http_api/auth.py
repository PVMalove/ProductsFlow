import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

import jwt
from dependency_injector.wiring import Provide, inject
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from kernel_platform.http.errors import ApiError
from kernel_platform.security import Actor, ActorRole

from core.application.ports import UserProjectionPort
from core.container import Container

_bearer = HTTPBearer(auto_error=False)

_AUTH_REQUIRED = ApiError(
    status_code=401, code="UNAUTHORIZED", message="Требуется авторизация"
)
_INVALID_TOKEN = ApiError(
    status_code=401, code="UNAUTHORIZED", message="Не удалось проверить токен"
)
_UNKNOWN_ACTOR = ApiError(
    status_code=401, code="UNAUTHORIZED", message="Пользователь неизвестен"
)
_ACCOUNT_DISABLED = ApiError(
    status_code=403, code="FORBIDDEN", message="Учётная запись отключена"
)


async def resolve_actor(
    user_id: uuid.UUID,
    projection: UserProjectionPort,
) -> Actor:
    """Строит transport-neutral `Actor` из собственной локальной проекции
    пользователя support — никогда из claims JWT (ADR 0005/0012).
    Deny-by-default: отсутствующая строка проекции — `401` (вызывающий
    может быть настоящим, но асинхронная проекция ещё не догнала), неактивная
    или tombstoned — `403`."""
    snapshot = await projection.get(user_id)
    if snapshot is None:
        raise _UNKNOWN_ACTOR
    if snapshot.deleted or not snapshot.is_active:
        raise _ACCOUNT_DISABLED
    return Actor(id=user_id, role=ActorRole(snapshot.role))


def build_auth() -> tuple[
    Callable[..., Awaitable[uuid.UUID]], Callable[..., Awaitable[Actor]]
]:
    @inject
    async def _verify_token(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
        verify: Annotated[
            Callable[[str], uuid.UUID], Depends(Provide[Container.verify_token])
        ],
    ) -> uuid.UUID:
        """Проверяет JWT локально, до обращения к проекции пользователя."""
        if credentials is None:
            raise _AUTH_REQUIRED
        try:
            return verify(credentials.credentials)
        except (
            jwt.InvalidTokenError,
            KeyError,
            ValueError,
            RuntimeError,
            OSError,
        ) as exc:
            raise _INVALID_TOKEN from exc

    @inject
    async def get_current_actor(
        user_id: Annotated[uuid.UUID, Depends(_verify_token)],
        projection: Annotated[
            UserProjectionPort, Depends(Provide[Container.projection])
        ],
    ) -> Actor:
        return await resolve_actor(user_id, projection)

    return _verify_token, get_current_actor
