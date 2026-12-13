import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

import httpx
from dependency_injector.wiring import Provide, inject
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from kernel_platform.security import ActorRole
from sqlalchemy.ext.asyncio import AsyncSession

from core.application.errors import ProductAccessDeniedError
from core.application.ports import Actor
from core.container import Container
from infrastructure.db.owner_read_model import get_owner_read_model
from infrastructure.identity_gateway import IdentityGateway

# `auto_error=False`: без заголовка — `None`, а не 401 — ADR 0008 требует
# анонимного просмотра там, где токен не обязателен; невалидный (но
# предъявленный) токен — всё равно ошибка, не тихий откат к анонимному виду.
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


@dataclass(frozen=True)
class AuthContext:
    """Проверенный вызывающий (issue #149): `user_id` — из `sub` токена,
    локален и не протухает (ADR 0011). `token` хранится рядом — единственный
    способ добрать `role`/`is_active` через `IdentityClient.fetch_current_user()`
    относится только к предъявителю именно этого токена."""

    token: str
    user_id: uuid.UUID


async def _authenticate(
    credentials: HTTPAuthorizationCredentials, identity: IdentityGateway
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


async def authenticate_request(
    request: Request, identity: IdentityGateway
) -> AuthContext:
    credentials = await _bearer_scheme(request)
    if credentials is None:
        raise HTTPException(
            401, "invalid_token", headers={"WWW-Authenticate": "Bearer"}
        )
    return await _authenticate(credentials, identity)


@dataclass(frozen=True)
class AuthDependencies:
    optional: Callable[..., Awaitable[AuthContext | None]]
    required: Callable[..., Awaitable[AuthContext]]
    writable: Callable[..., Awaitable[AuthContext]]


def build_auth() -> AuthDependencies:
    @inject
    async def get_optional_auth(
        credentials: Annotated[
            HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)
        ],
        identity: Annotated[IdentityGateway, Depends(Provide[Container.identity])],
    ) -> AuthContext | None:
        if credentials is None:
            return None
        return await _authenticate(credentials, identity)

    @inject
    async def get_required_auth(
        credentials: Annotated[
            HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)
        ],
        identity: Annotated[IdentityGateway, Depends(Provide[Container.identity])],
    ) -> AuthContext:
        if credentials is None:
            raise _AUTH_REQUIRED
        return await _authenticate(credentials, identity)

    @inject
    async def require_writable_actor(
        auth: Annotated[AuthContext, Depends(get_required_auth)],
        session: Annotated[AsyncSession, Depends(Provide[Container.request_session])],
    ) -> AuthContext:
        owner = await get_owner_read_model(session, auth.user_id, for_write=True)
        if owner is not None and not owner.is_active:
            raise ProductAccessDeniedError
        return auth

    return AuthDependencies(
        get_optional_auth, get_required_auth, require_writable_actor
    )


def to_actor(auth: AuthContext) -> Actor:
    return Actor(user_id=auth.user_id, token=auth.token)


async def is_admin(auth: AuthContext | None, identity: IdentityGateway) -> bool:
    """ADR 0011 «Админская ветка»: синхронная сверка, вызывается только там,
    где доступ действительно решается ролью — не на каждый аутентифицированный
    запрос. Недоступность identity здесь — fail closed (503), а не «считать
    не-админом»: тихий откат замаскировал бы отказ инфраструктуры под
    обычный `403`."""
    if auth is None:
        return False
    try:
        info = await identity.fetch_current_user(auth.token)
    except httpx.HTTPError as exc:
        raise _IDENTITY_UNAVAILABLE from exc
    return info.role == ActorRole.ADMIN and info.is_active


async def ensure_owner_or_admin(
    auth: AuthContext, product_user_id: uuid.UUID, identity: IdentityGateway
) -> None:
    """Владение проверяется локально и первым — не протухает (ADR 0011),
    синхронный вызов к identity не нужен вовсе. Только если владение не
    совпало, доступ может дать ещё и роль — и только тогда выполняется
    синхронная сверка."""
    if auth.user_id == product_user_id:
        return
    if await is_admin(auth, identity):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN, detail="Нет прав на этот товар"
    )
