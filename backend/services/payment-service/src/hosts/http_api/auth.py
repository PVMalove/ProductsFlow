import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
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


@dataclass(frozen=True)
class AuthContext:
    """Проверенный субъект JWT, используемый для проверки владельца платежа."""

    token: str
    user_id: uuid.UUID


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


def build_auth() -> AuthDependency:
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

    return get_required_auth
