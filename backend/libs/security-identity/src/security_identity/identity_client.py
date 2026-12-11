# ruff: noqa: E501
import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from jwt.algorithms import RSAAlgorithm

logger = logging.getLogger(__name__)
ALGORITHM = "RS256"
DEFAULT_JWKS_PATH = "/.well-known/jwks.json"
DEFAULT_USERS_ME_PATH = "/api/v1/users/me"
DEFAULT_TTL_SECONDS = 600.0
DEFAULT_UNKNOWN_KID_THROTTLE_SECONDS = 60.0
DEFAULT_FAILURE_BACKOFF_SECONDS = 5.0
DEFAULT_JWKS_TIMEOUT_SECONDS = 5.0


@dataclass(frozen=True)
class CurrentUserInfo:
    """`id` — GUID (`identity.UserId`), не `int`: тип
    следовал за отсутствовавшим доменом `User` на момент issue #87, теперь
    рассинхронизирован с ним."""

    id: uuid.UUID
    role: str
    is_active: bool


class IdentityClient:
    """HTTP-клиент к identity, общий для JWKS-верификации и синхронного добора
    текущего пользователя : один httpx.AsyncClient, один таймаут и
    retry на оба метода — оба решают версии одного вопроса «кто вызывающий
    с точки зрения identity» для одного и того же bearer-токена.

    `verify_token()` проверяет RS256-токены identity локально по
    закэшированному публичному ключу — без сетевого вызова на каждый запрос
    (TD §4.1). Кэш живёт TTL; незнакомый kid вызывает ровно один
    внеочередной refetch, троттлированный отдельным окном, чтобы поток
    токенов с выдуманным kid не превращался в усилитель запросов к identity.

    `fetch_current_user()` добирает `id`/`role`/`is_active` через
    `GET /api/v1/users/me`  — ничего не кэширует между вызовами:
     отводит этому кэшу время жизни строго в пределах одного
    HTTP-запроса, а гарантировать «не больше одного вызова на запрос» может
    только вызывающий код (request-scoped middleware), не сам клиент.
    """

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        *,
        jwks_path: str = DEFAULT_JWKS_PATH,
        users_me_path: str = DEFAULT_USERS_ME_PATH,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        unknown_kid_throttle_seconds: float = DEFAULT_UNKNOWN_KID_THROTTLE_SECONDS,
        failure_backoff_seconds: float = DEFAULT_FAILURE_BACKOFF_SECONDS,
        jwks_timeout_seconds: float = DEFAULT_JWKS_TIMEOUT_SECONDS,
        issuer: str | None = None,
        audience: str | None = None,
        required_claims: tuple[str, ...] = (),
    ) -> None:
        """Инициализирует HTTP-клиент для похода в identity сервис."""
        self._http_client = http_client
        self._jwks_path = jwks_path
        self._issuer = issuer
        self._audience = audience
        self._required_claims = required_claims
        self._users_me_path = users_me_path
        self._ttl_seconds = ttl_seconds
        self._unknown_kid_throttle_seconds = unknown_kid_throttle_seconds
        self._failure_backoff_seconds = failure_backoff_seconds
        self._jwks_timeout_seconds = jwks_timeout_seconds
        self._refresh_lock = asyncio.Lock()
        self._last_failed_fetch_at: float | None = None
        self._keys: dict[str, Any] = {}
        self._fetched_at: float | None = None
        self._last_unknown_kid_refetch_at: float | None = None

    async def preload(self) -> None:
        """Идемпотентно фетчит JWKS ключи при старте.

        Не роняет приложение при сетевом сбое (перехватывает `Exception`). Если ключи не загрузятся здесь, клиент лениво сфетчит их при первой реальной верификации."""
        try:
            async with self._refresh_lock:
                if self._is_stale():
                    await self._fetch()
        except Exception:
            logger.warning("Не удалось предзагрузить JWKS при старте", exc_info=True)

    async def verify_token(self, token: str) -> dict[str, Any]:
        """Локально валидирует JWT токен.

        Декодирует заголовок, дергает `kid`. Ищет публичный RSA ключ в кэше JWKS. Декодирует пайлоад алгоритмом RS256. Может лениво триггернуть `_fetch` или `_maybe_refetch_for_unknown_kid`, если ключей нет или kid незнакомый.

        Args:
            token (str): Сырой JWT токен.

        Returns:
            dict[str, Any]: Распакованный payload токена.

        Raises:
            jwt.InvalidTokenError: Если токен протух, подпись не сошлась или `kid` так и не найден."""
        kid = jwt.get_unverified_header(token).get("kid")
        if not isinstance(kid, str) or not kid:
            raise jwt.InvalidTokenError("Token must have a key ID")
        key = await self._resolve_key(kid)
        result: dict[str, Any] = jwt.decode(
            token,
            key=key,
            algorithms=[ALGORITHM],
            issuer=self._issuer,
            audience=self._audience,
            options={"require": list(self._required_claims)},
        )
        return result

    async def fetch_current_user(self, token: str) -> CurrentUserInfo:
        """Синхронно добирает инфу о юзере из identity сервиса.

        Делает GET запрос в `/api/v1/users/me` с переданным токеном. Мапит JSON ответ в `CurrentUserInfo`.

        Args:
            token (str): Bearer токен.

        Returns:
            CurrentUserInfo: DTO с id, ролью и статусом юзера.

        Raises:
            httpx.HTTPStatusError: При 401/403 или других не-2xx ответах от identity."""
        response = await self._http_client.get(
            self._users_me_path, headers={"Authorization": f"Bearer {token}"}
        )
        response.raise_for_status()
        body = response.json()
        user = body.get("data", body)
        return CurrentUserInfo(
            id=uuid.UUID(user["id"]),
            role=user["role"],
            is_active=user["is_active"],
        )

    async def _resolve_key(self, kid: str) -> Any:
        if not self._is_stale() and kid in self._keys:
            return self._keys[kid]

        async with self._refresh_lock:
            fresh = not self._is_stale()
            if fresh and kid in self._keys:
                return self._keys[kid]

            now = time.monotonic()
            if (
                self._last_failed_fetch_at is not None
                and now - self._last_failed_fetch_at < self._failure_backoff_seconds
            ):
                raise httpx.RequestError("JWKS refresh is temporarily unavailable")

            if fresh:
                if (
                    self._last_unknown_kid_refetch_at is not None
                    and now - self._last_unknown_kid_refetch_at
                    < self._unknown_kid_throttle_seconds
                ):
                    raise jwt.InvalidTokenError("Unknown key ID")
                self._last_unknown_kid_refetch_at = now

            try:
                await self._fetch()
            except httpx.HTTPError, TimeoutError, ValueError, jwt.PyJWTError:
                self._last_failed_fetch_at = time.monotonic()
                raise

            if kid not in self._keys:
                raise jwt.InvalidTokenError("Unknown key ID")
            return self._keys[kid]

    def _is_stale(self) -> bool:
        return (
            self._fetched_at is None
            or time.monotonic() - self._fetched_at >= self._ttl_seconds
        )

    async def _fetch(self) -> None:
        async with asyncio.timeout(self._jwks_timeout_seconds):
            response = await self._http_client.get(self._jwks_path)
            response.raise_for_status()

        body = response.json()
        if not isinstance(body, dict) or not isinstance(body.get("keys"), list):
            raise ValueError("Invalid JWKS document")
        keys: dict[str, Any] = {}
        for jwk in body["keys"]:
            if not isinstance(jwk, dict):
                continue
            kid = jwk.get("kid")
            if (
                not isinstance(kid, str)
                or not kid
                or jwk.get("kty") != "RSA"
                or jwk.get("use") not in (None, "sig")
                or jwk.get("alg") not in (None, ALGORITHM)
                or not _allows_verification(jwk.get("key_ops"))
            ):
                continue
            key = RSAAlgorithm.from_jwk(jwk)
            if not isinstance(key, RSAPublicKey) or key.key_size < 2_048:
                continue
            if kid in keys:
                raise ValueError("Duplicate key ID in JWKS")
            keys[kid] = key
        if not keys:
            raise ValueError("JWKS contains no suitable signing keys")
        self._keys = keys
        self._fetched_at = time.monotonic()
        self._last_failed_fetch_at = None


def _allows_verification(operations: object) -> bool:
    return operations is None or (
        isinstance(operations, list) and (not operations or "verify" in operations)
    )
