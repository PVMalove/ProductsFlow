from dataclasses import dataclass
from uuid import UUID

import httpx
import jwt

from kernel_platform.security.identity_client import IdentityClient

_ACCESS_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:access_token"


class InvalidAccessToken(Exception):
    pass


class KeycloakUnavailable(Exception):
    pass


@dataclass(frozen=True)
class KeycloakSubject:
    subject: UUID
    user_id: UUID
    expires_at: int


class KeycloakAccessVerifier:
    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        issuer: str,
        jwks_url: str,
        audience: str,
        authorized_party: str,
        scope: str,
    ) -> None:
        self._jwt = IdentityClient(
            http,
            issuer=issuer,
            jwks_path=jwks_url,
            audience=audience,
            required_claims=("iss", "aud", "exp", "sub", "pf_user_id", "azp", "scope"),
        )
        self._audience = audience
        self._authorized_party = authorized_party
        self._scope = scope

    async def verify(self, token: str) -> KeycloakSubject:
        try:
            claims = await self._jwt.verify_token(token)
            subject = UUID(claims["sub"])
            user_id = UUID(claims["pf_user_id"])
            if (
                not subject.int
                or not user_id.int
                or claims["azp"] != self._authorized_party
                or claims["aud"] not in (self._audience, [self._audience])
                or self._scope not in claims["scope"].split()
            ):
                raise ValueError("invalid subject or delegation")
            return KeycloakSubject(subject, user_id, int(claims["exp"]))
        except httpx.HTTPError:
            raise KeycloakUnavailable from None
        except ValueError, KeyError, TypeError, AttributeError, jwt.PyJWTError:
            raise InvalidAccessToken from None


class KeycloakExchange:
    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        issuer: str,
        jwks_url: str,
        client_id: str,
        client_secret: str,
        audience: str,
        scope: str,
    ) -> None:
        self._http = http
        self._token_url = issuer.rstrip("/") + "/protocol/openid-connect/token"
        self._auth = (client_id, client_secret)
        self._audience = audience
        self._scope = scope
        self._verifier = KeycloakAccessVerifier(
            http,
            issuer=issuer,
            jwks_url=jwks_url,
            audience=audience,
            authorized_party=client_id,
            scope=scope,
        )

    async def exchange(self, token: str, subject: KeycloakSubject) -> str:
        try:
            response = await self._http.post(
                self._token_url,
                auth=self._auth,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                    "subject_token": token,
                    "subject_token_type": _ACCESS_TOKEN_TYPE,
                    "requested_token_type": _ACCESS_TOKEN_TYPE,
                    "audience": self._audience,
                    "scope": self._scope,
                },
            )
            response.raise_for_status()
            body = response.json()
            delegated = body["access_token"]
            if (
                not isinstance(delegated, str)
                or body.get("token_type", "").lower() != "bearer"
                or body.get("issued_token_type") != _ACCESS_TOKEN_TYPE
                or "refresh_token" in body
            ):
                raise InvalidAccessToken
            target = await self._verifier.verify(delegated)
            if (
                target.subject != subject.subject
                or target.user_id != subject.user_id
                or target.expires_at > subject.expires_at
            ):
                raise InvalidAccessToken
            return delegated
        except (
            httpx.HTTPError,
            InvalidAccessToken,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
        ):
            raise KeycloakUnavailable from None
