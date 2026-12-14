from typing import Any
from uuid import UUID

import grpc
import httpx
import jwt
from contracts_grpc import identity_profile_pb2 as messages
from contracts_grpc import identity_profile_pb2_grpc as services
from security_identity.identity_client import IdentityClient

from core.application.profile import Profile, ProfileFailure
from infrastructure.grpc_resilience import GrpcCallExecutor, GrpcCircuitOpen
from infrastructure.settings import Settings

_BFF_CLIENT = "productsflow-bff"
_IOS_CLIENT = "productsflow-ios"
_PROFILE_AUDIENCE = "identity-profile"
_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:access_token"
_REQUIRED_CLAIMS = ("iss", "aud", "sub", "exp", "azp", "pf_user_id")


def _profile_id(claims: dict[str, Any]) -> UUID:
    return UUID(claims["pf_user_id"])


class KeycloakProfileGateway:
    def __init__(
        self,
        http: httpx.AsyncClient,
        channel: grpc.aio.Channel,
        *,
        issuer: str,
        jwks_url: str,
        client_secret: str,
        timeout: float,
        authorized_party: str = _IOS_CLIENT,
        executor: GrpcCallExecutor | None = None,
    ) -> None:
        self._http = http
        self._token_url = issuer.rstrip("/") + "/protocol/openid-connect/token"
        self._secret = client_secret
        self._stub = services.IdentityProfileServiceStub(channel)
        self._timeout = timeout
        self._executor = executor or GrpcCallExecutor.configured(
            "identity-profile", Settings()
        )
        self._authorized_party = authorized_party
        self._source = IdentityClient(
            http,
            jwks_path=jwks_url,
            issuer=issuer,
            audience=_BFF_CLIENT,
            required_claims=_REQUIRED_CLAIMS,
        )
        self._delegated = IdentityClient(
            http,
            jwks_path=jwks_url,
            issuer=issuer,
            audience=_PROFILE_AUDIENCE,
            required_claims=_REQUIRED_CLAIMS,
        )

    async def get_current(self, subject_token: str) -> Profile:
        try:
            source = await self._source.verify_token(subject_token)
            user_id = _profile_id(source)
            if source["azp"] != self._authorized_party or not user_id.int:
                raise ValueError("invalid iOS subject")
        except httpx.HTTPError:
            raise ProfileFailure("profile_unavailable", 503) from None
        except ValueError, TypeError, AttributeError, KeyError, jwt.PyJWTError:
            raise ProfileFailure("invalid_token", 401) from None

        token = await self._exchange(subject_token, source, user_id)
        try:
            result = await self._executor.execute(
                self._stub.GetCurrentUserProfile,
                messages.GetCurrentUserProfileRequest(),
                metadata=(("authorization", "Bearer " + token),),
                timeout=self._timeout,
                retry_read=True,
            )
        except GrpcCircuitOpen:
            raise ProfileFailure("profile_unavailable", 503) from None
        except grpc.aio.AioRpcError as exc:
            match exc.code():
                case grpc.StatusCode.UNAUTHENTICATED:
                    raise ProfileFailure("invalid_token", 401) from None
                case grpc.StatusCode.PERMISSION_DENIED:
                    raise ProfileFailure("profile_access_denied", 403) from None
                case grpc.StatusCode.NOT_FOUND:
                    raise ProfileFailure("profile_not_found", 404) from None
                case _:
                    raise ProfileFailure("profile_unavailable", 503) from None
        if result.user_id != str(user_id) or not result.role:
            raise ProfileFailure("profile_unavailable", 503)
        return Profile(user_id, result.role, result.is_active)

    async def _exchange(
        self, subject_token: str, source: dict[str, Any], user_id: UUID
    ) -> str:
        try:
            response = await self._http.post(
                self._token_url,
                auth=(_BFF_CLIENT, self._secret),
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                    "subject_token": subject_token,
                    "subject_token_type": _TOKEN_TYPE,
                    "requested_token_type": _TOKEN_TYPE,
                    "audience": _PROFILE_AUDIENCE,
                    "scope": _PROFILE_AUDIENCE,
                },
            )
            if (
                response.status_code == 400
                and response.json().get("error") == "invalid_grant"
            ):
                raise ProfileFailure("invalid_token", 401)
            response.raise_for_status()
            payload = response.json()
            token = payload["access_token"]
            if (
                not isinstance(token, str)
                or payload.get("token_type", "").lower() != "bearer"
                or payload.get("issued_token_type") != _TOKEN_TYPE
                or "refresh_token" in payload
            ):
                raise ValueError("invalid exchange response")
            delegated = await self._delegated.verify_token(token)
            if (
                delegated["aud"] not in (_PROFILE_AUDIENCE, [_PROFILE_AUDIENCE])
                or delegated["azp"] != _BFF_CLIENT
                or delegated["sub"] != source["sub"]
                or _profile_id(delegated) != user_id
                or int(delegated["exp"]) > int(source["exp"])
                or _PROFILE_AUDIENCE not in delegated.get("scope", "").split()
            ):
                raise ValueError("invalid delegated token")
        except (
            httpx.HTTPError,
            ValueError,
            TypeError,
            AttributeError,
            KeyError,
            jwt.PyJWTError,
        ):
            raise ProfileFailure("profile_unavailable", 503) from None
        return token
