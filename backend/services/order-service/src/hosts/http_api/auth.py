import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Annotated

import httpx
from dependency_injector.wiring import Provide, inject
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from kernel_platform.security import ActorRole
from kernel_platform.security.identity_client import IdentityClient

from core.container import Container

# `auto_error=False`: обрабатываем отсутствие токена сами (401 через
# `_AUTH_REQUIRED`), а не полагаемся на дефолтное поведение HTTPBearer.
_bearer_scheme = HTTPBearer(auto_error=False)

_INVALID_TOKEN = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED, detail="Не удалось проверить токен"
)
_AUTH_REQUIRED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED, detail="Требуется авторизация"
)
_IDENTITY_UNAVAILABLE = HTTPException(
    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
    detail="identity-service недоступен",
)
_INACTIVE_USER = HTTPException(
    status_code=status.HTTP_403_FORBIDDEN, detail="Аккаунт деактивирован"
)


@dataclass(frozen=True)
class AuthContext:
    """Проверенный вызывающий: `user_id` — из `sub` токена (дешёвая JWKS-
    верификация, зеркалит payment/inventory-service's `AuthContext`,
    архитектурный бриф issue #369 D2). Любой аутентифицированный пользователь
    допускается ко всем операциям над собственной корзиной — роль не
    проверяется, синхронный `fetch_current_user()` не требуется вовсе."""

    token: str
    user_id: uuid.UUID
    role: ActorRole = ActorRole.USER


async def _authenticate(
    credentials: HTTPAuthorizationCredentials, identity: IdentityClient
) -> AuthContext:
    token = credentials.credentials
    try:
        payload = await identity.verify_token(token)
    except Exception as exc:
        raise _INVALID_TOKEN from exc

    sub = payload.get("sub")
    if sub is None:
        raise _INVALID_TOKEN
    try:
        user_id = uuid.UUID(str(sub))
    except ValueError as exc:
        raise _INVALID_TOKEN from exc
    return AuthContext(token=token, user_id=user_id)


AuthDependency = Callable[..., Awaitable[AuthContext]]


def build_auth() -> tuple[AuthDependency, AuthDependency]:
    @inject
    async def get_required_auth(
        credentials: Annotated[
            HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)
        ],
        identity: Annotated[IdentityClient, Depends(Provide[Container.identity])],
    ) -> AuthContext:
        if credentials is None:
            raise _AUTH_REQUIRED
        return await _authenticate(credentials, identity)

    @inject
    async def require_active_user(
        auth: Annotated[AuthContext, Depends(get_required_auth)],
        identity: Annotated[IdentityClient, Depends(Provide[Container.identity])],
    ) -> AuthContext:
        """Сверяет активность и роль в Identity для checkout и доступа к заказу."""
        try:
            info = await identity.fetch_current_user(auth.token)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == status.HTTP_401_UNAUTHORIZED:
                raise _INVALID_TOKEN from exc
            if exc.response.status_code == status.HTTP_403_FORBIDDEN:
                raise _INACTIVE_USER from exc
            raise _IDENTITY_UNAVAILABLE from exc
        except httpx.HTTPError as exc:
            raise _IDENTITY_UNAVAILABLE from exc
        if info.id != auth.user_id:
            raise _INVALID_TOKEN
        if not info.is_active:
            raise _INACTIVE_USER
        role = ActorRole.ADMIN if info.role == ActorRole.ADMIN.value else ActorRole.USER
        return replace(auth, role=role)

    return get_required_auth, require_active_user
