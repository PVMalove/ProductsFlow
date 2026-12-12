import asyncio
import base64
import hashlib
import hmac
import re
import secrets
import time
from urllib.parse import unquote, urlencode, urlsplit

import httpx
import jwt
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, Field, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError
from security_identity.identity_client import IdentityClient
from security_identity.keycloak_access import (
    InvalidAccessToken,
    KeycloakAccessVerifier,
    KeycloakUnavailable,
)

_WEB_CLIENT = "productsflow-web"
_LOGIN_SECONDS = 300
_SESSION_SECONDS = 8 * 3600
_REFRESH_MARGIN = 75
_KEY_FORMAT = re.compile(r"[A-Za-z0-9_-]{43}")


class WebAuthFailure(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class LoginAttempt(BaseModel):
    cookie: str = Field(repr=False)
    verifier: str = Field(repr=False)
    nonce: str = Field(repr=False)
    return_to: str


class WebSession(BaseModel):
    access_token: str = Field(repr=False)
    refresh_token: str = Field(repr=False)
    csrf_token: str = Field(repr=False)
    subject: str
    user_id: str
    expires_at: int


class EncryptedSessions:
    def __init__(
        self, redis: Redis, cipher_key: bytes, previous: tuple[bytes, ...] = ()
    ) -> None:
        self.redis = redis
        keys = (cipher_key, *previous)
        self._cipher_id = hashlib.sha256(cipher_key).digest()[:8]
        self._ciphers = {hashlib.sha256(key).digest()[:8]: AESGCM(key) for key in keys}

    def _pack(self, key: str, value: BaseModel) -> bytes:
        nonce = secrets.token_bytes(12)
        return (
            self._cipher_id
            + nonce
            + self._ciphers[self._cipher_id].encrypt(
                nonce, value.model_dump_json().encode(), key.encode()
            )
        )

    def _read[T: BaseModel](
        self, key: str, value: bytes | str | None, model: type[T]
    ) -> T | None:
        if value is None:
            return None
        if not isinstance(value, bytes):
            raise WebAuthFailure("session_unavailable", 503)
        try:
            raw = self._ciphers[value[:8]].decrypt(
                value[8:20], value[20:], key.encode()
            )
            return model.model_validate_json(raw)
        except ValueError, InvalidTag, ValidationError:
            raise WebAuthFailure("session_unavailable", 503) from None

    async def save_login(self, state: str, attempt: LoginAttempt) -> None:
        key = f"storefront:oidc:{state}"
        await self.redis.set(key, self._pack(key, attempt), ex=_LOGIN_SECONDS)

    async def consume_login(self, state: str, cookie: str) -> LoginAttempt | None:
        if not _KEY_FORMAT.fullmatch(state) or not _KEY_FORMAT.fullmatch(cookie):
            return None
        key = f"storefront:oidc:{state}"
        raw = await self.redis.get(key)
        attempted = self._read(key, raw, LoginAttempt)
        if attempted is None or not hmac.compare_digest(attempted.cookie, cookie):
            return None
        return self._read(key, await self.redis.getdel(key), LoginAttempt)

    def session_key(self, sid: str) -> str:
        return "storefront:web:" + hashlib.sha256(sid.encode()).hexdigest()

    async def get(self, sid: str) -> WebSession | None:
        if not _KEY_FORMAT.fullmatch(sid):
            return None
        key = self.session_key(sid)
        return self._read(key, await self.redis.get(key), WebSession)

    async def create(self, session: WebSession, ttl: int) -> str:
        sid = secrets.token_urlsafe(32)
        key = self.session_key(sid)
        await self.redis.set(key, self._pack(key, session), ex=ttl, nx=True)
        return sid

    async def replace(self, sid: str, session: WebSession) -> bool:
        key = self.session_key(sid)
        return bool(
            await self.redis.set(key, self._pack(key, session), xx=True, keepttl=True)
        )

    async def delete(self, sid: str) -> None:
        if _KEY_FORMAT.fullmatch(sid):
            await self.redis.delete(self.session_key(sid))


def _local_return(value: str) -> str:
    decoded = unquote(value)
    parsed = urlsplit(decoded)
    if (
        not decoded.startswith("/")
        or decoded.startswith("//")
        or "\\" in decoded
        or parsed.scheme
        or parsed.netloc
        or any(ord(char) < 32 for char in decoded)
    ):
        raise WebAuthFailure("invalid_return_to", 400)
    return value


class WebSessions:
    def __init__(
        self,
        http: httpx.AsyncClient,
        store: EncryptedSessions,
        *,
        issuer: str,
        jwks_url: str,
        public_origin: str,
        web_secret: str,
    ) -> None:
        self._http = http
        self._store = store
        self._endpoints = issuer.rstrip("/") + "/protocol/openid-connect"
        self.origin = public_origin.rstrip("/")
        self._callback = self.origin + "/api/web/v1/auth/callback"
        self._client = (_WEB_CLIENT, web_secret)
        self._id = IdentityClient(
            http,
            jwks_path=jwks_url,
            issuer=issuer,
            audience=_WEB_CLIENT,
            required_claims=("iss", "aud", "exp", "sub", "nonce"),
        )
        self._access = KeycloakAccessVerifier(
            http,
            issuer=issuer,
            jwks_url=jwks_url,
            audience="productsflow-bff",
            authorized_party=_WEB_CLIENT,
            scope="bff-access",
        )

    async def is_ready(self) -> bool:
        try:
            async with asyncio.timeout(3):
                return bool(await self._store.redis.ping())
        except RedisError, OSError, TimeoutError:
            return False

    async def login(self, return_to: str) -> tuple[str, str]:
        state = secrets.token_urlsafe(32)
        attempt = LoginAttempt(
            cookie=secrets.token_urlsafe(32),
            verifier=secrets.token_urlsafe(48),
            nonce=secrets.token_urlsafe(32),
            return_to=_local_return(return_to),
        )
        try:
            await self._store.save_login(state, attempt)
        except RedisError:
            raise WebAuthFailure("session_unavailable", 503) from None
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(attempt.verifier.encode()).digest()
        )
        query = urlencode(
            {
                "client_id": _WEB_CLIENT,
                "redirect_uri": self._callback,
                "response_type": "code",
                "scope": "openid",
                "state": state,
                "nonce": attempt.nonce,
                "code_challenge": challenge.rstrip(b"=").decode(),
                "code_challenge_method": "S256",
            }
        )
        return self._endpoints + "/auth?" + query, attempt.cookie

    async def callback(
        self, code: str, state: str, cookie: str, previous_session: str
    ) -> tuple[str, str]:
        try:
            attempt = await self._store.consume_login(state, cookie)
            if attempt is None:
                raise WebAuthFailure("invalid_login_state", 400)
            response = await self._token(
                {
                    "grant_type": "authorization_code",
                    "code": code,
                    "code_verifier": attempt.verifier,
                    "redirect_uri": self._callback,
                }
            )
            session = await self._session(response, csrf=secrets.token_urlsafe(32))
            identity = await self._id.verify_token(response["id_token"])
            if identity["nonce"] != attempt.nonce or identity["sub"] != session.subject:
                raise WebAuthFailure("invalid_login_token", 401)
            requested_ttl = int(response.get("refresh_expires_in", _SESSION_SECONDS))
            ttl = (
                min(_SESSION_SECONDS, requested_ttl)
                if requested_ttl > 0
                else _SESSION_SECONDS
            )
            sid = await self._store.create(session, ttl)
            await self._store.delete(previous_session)
            return sid, attempt.return_to
        except RedisError, httpx.HTTPError, KeycloakUnavailable:
            raise WebAuthFailure("session_unavailable", 503) from None
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            jwt.PyJWTError,
            InvalidAccessToken,
        ):
            raise WebAuthFailure("invalid_login_token", 401) from None

    async def fetch(self, sid: str, *, refresh: bool) -> WebSession | None:
        try:
            session = await self._store.get(sid)
            if (
                session is None
                or not refresh
                or session.expires_at > time.time() + _REFRESH_MARGIN
            ):
                return session
            async with self._store.redis.lock(
                self._store.session_key(sid) + ":refresh",
                timeout=30,
                blocking_timeout=4,
            ):
                session = await self._store.get(sid)
                if (
                    session is None
                    or session.expires_at > time.time() + _REFRESH_MARGIN
                ):
                    return session
                return await self._refresh(sid, session)
        except RedisError, httpx.HTTPError, KeycloakUnavailable:
            raise WebAuthFailure("session_unavailable", 503) from None

    async def _refresh(self, sid: str, previous: WebSession) -> WebSession | None:
        try:
            data = await self._token(
                {
                    "grant_type": "refresh_token",
                    "refresh_token": previous.refresh_token,
                }
            )
            renewed = await self._session(data, csrf=previous.csrf_token)
            if (
                renewed.subject != previous.subject
                or renewed.user_id != previous.user_id
            ):
                raise InvalidAccessToken
        except InvalidAccessToken, ValueError, KeyError, TypeError, AttributeError:
            await self._store.delete(sid)
            return None
        return renewed if await self._store.replace(sid, renewed) else None

    async def logout(self, sid: str) -> None:
        try:
            async with self._store.redis.lock(
                self._store.session_key(sid) + ":refresh",
                timeout=30,
                blocking_timeout=4,
            ):
                session = await self._store.get(sid)
                await self._store.delete(sid)
        except RedisError:
            raise WebAuthFailure("session_unavailable", 503) from None
        if session is None:
            return
        try:
            response = await self._http.post(
                self._endpoints + "/logout",
                auth=self._client,
                data={"refresh_token": session.refresh_token},
            )
            response.raise_for_status()
        except httpx.HTTPError:
            raise WebAuthFailure("logout_upstream_unavailable", 503) from None

    async def _token(self, data: dict[str, str]) -> dict:
        response = await self._http.post(
            self._endpoints + "/token", auth=self._client, data=data
        )
        if (
            response.status_code == 400
            and response.json().get("error") == "invalid_grant"
        ):
            raise InvalidAccessToken
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict) or not isinstance(body.get("access_token"), str):
            raise InvalidAccessToken
        return body

    async def _session(self, tokens: dict, *, csrf: str) -> WebSession:
        jwt_subject = await self._access.verify(tokens["access_token"])
        if tokens.get("token_type", "").lower() != "bearer" or (
            not isinstance(tokens["refresh_token"], str) or not tokens["refresh_token"]
        ):
            raise InvalidAccessToken
        return WebSession(
            access_token=tokens["access_token"],
            refresh_token=tokens["refresh_token"],
            csrf_token=csrf,
            subject=str(jwt_subject.subject),
            user_id=str(jwt_subject.user_id),
            expires_at=jwt_subject.expires_at,
        )
