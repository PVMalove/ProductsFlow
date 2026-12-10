"""Minimal profile RPC for delegated Keycloak tokens."""

import asyncio
import uuid
from pathlib import Path
from typing import NoReturn
from urllib.parse import urlsplit

import grpc
import httpx
import jwt
from kernel_platform.grpc_contracts import identity_profile_pb2 as messages
from kernel_platform.grpc_contracts import identity_profile_pb2_grpc as services
from kernel_platform.security.identity_client import IdentityClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.application.queries.get_current_user import (
    GetCurrentUserHandler,
    GetCurrentUserQuery,
)
from core.container import Container, build_container, resolve, resources
from core.domain.value_objects.user_id import UserId
from infrastructure.db.entity_configurations.models import KeycloakSyncJobModel
from infrastructure.db.keycloak_links import find_profile_id
from infrastructure.db.user_repository import SqlUserQueryRepository
from settings import settings

PROFILE_AUDIENCE = "identity-profile"


async def _abort(
    context: grpc.aio.ServicerContext, status: grpc.StatusCode, detail: str
) -> NoReturn:
    await context.abort(status, detail)
    raise AssertionError("gRPC abort returned")


class ProfileService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        verifier: IdentityClient,
        clients: frozenset[str],
    ) -> None:
        self._sessions = sessions
        self._verifier = verifier
        self._clients = clients

    async def GetCurrentUserProfile(
        self,
        request: messages.GetCurrentUserProfileRequest,
        context: grpc.aio.ServicerContext,
    ) -> messages.UserProfile:
        tokens = [
            value
            for key, value in context.invocation_metadata()
            if key == "authorization" and isinstance(value, str)
        ]
        if len(tokens) != 1:
            await _abort(context, grpc.StatusCode.UNAUTHENTICATED, "invalid_token")
        scheme, _, token = tokens[0].partition(" ")
        if scheme.lower() != "bearer" or not token:
            await _abort(context, grpc.StatusCode.UNAUTHENTICATED, "invalid_token")
        try:
            claims = await self._verifier.verify_token(token)
            client = claims["azp"]
            if not isinstance(client, str) or client not in self._clients:
                raise ValueError("unknown client")
            raw_user_id = claims["pf_user_id"]
            if not isinstance(raw_user_id, str):
                raise ValueError("missing profile ID")
            issuer, subject = claims["iss"], uuid.UUID(claims["sub"])
            user_id = uuid.UUID(raw_user_id)
            if not user_id.int or not subject.int:
                raise ValueError("empty profile ID")
        except httpx.HTTPError:
            await _abort(context, grpc.StatusCode.UNAVAILABLE, "keycloak_unavailable")
        except ValueError, TypeError, KeyError, jwt.PyJWTError:
            await _abort(context, grpc.StatusCode.UNAUTHENTICATED, "invalid_token")

        async with self._sessions() as session:
            if await find_profile_id(session, issuer, subject) != user_id:
                await _abort(
                    context, grpc.StatusCode.PERMISSION_DENIED, "profile_link_invalid"
                )
            handler = GetCurrentUserHandler(SqlUserQueryRepository(session))
            result = await handler.execute(GetCurrentUserQuery(UserId.create(user_id)))
            synchronization = await session.get(KeycloakSyncJobModel, user_id)
        if result.is_err:
            await _abort(context, grpc.StatusCode.NOT_FOUND, "profile_not_found")
        user = result.value
        return messages.UserProfile(
            user_id=str(user.id),
            role=user.role.value,
            is_active=user.is_active
            and (
                synchronization is None
                or (
                    synchronization.desired_enabled
                    and synchronization.completed_at is not None
                )
            ),
        )


def _bind(
    server: grpc.aio.Server, *, production: bool, bind: str, key: str, cert: str
) -> None:
    if key and cert:
        credentials = grpc.ssl_server_credentials(
            [(Path(key).read_bytes(), Path(cert).read_bytes())]
        )
        server.add_secure_port(bind, credentials)
    elif production or key or cert:
        raise RuntimeError("Identity profile requires both TLS certificate and key")
    else:
        server.add_insecure_port(bind)


async def main(container: Container | None = None) -> None:
    graph = container if container is not None else build_container(settings)
    issuer = graph.config.identity_profile_keycloak_issuer()
    jwks_url = graph.config.identity_profile_keycloak_jwks_url()
    clients = frozenset(
        client.strip()
        for client in graph.config.identity_profile_keycloak_clients().split(",")
        if client.strip()
    )
    production = graph.config.app_env() in {"prod", "production"}
    allowed_schemes = {"https"} if production else {"http", "https"}
    if not clients or any(
        (url := urlsplit(value)).scheme not in allowed_schemes or not url.hostname
        for value in (issuer, jwks_url)
    ):
        raise RuntimeError(
            "Identity profile requires trusted Keycloak settings and allowed clients"
        )

    async with resources(graph.engine, graph.sessionmaker, graph.profile_http):
        http = await resolve(graph.profile_http)
        verifier = IdentityClient(
            http,
            jwks_path=jwks_url,
            issuer=issuer,
            audience=PROFILE_AUDIENCE,
            required_claims=("exp", "iss", "aud", "sub", "azp", "pf_user_id"),
        )
        await verifier.preload()
        sessions = await resolve(graph.sessionmaker)
        server = grpc.aio.server(options=(("grpc.max_receive_message_length", 4096),))
        services.add_IdentityProfileServiceServicer_to_server(
            ProfileService(sessions, verifier, clients),
            server,
        )
        _bind(
            server,
            production=production,
            bind=graph.config.identity_profile_grpc_bind(),
            key=graph.config.identity_profile_tls_key_file(),
            cert=graph.config.identity_profile_tls_cert_file(),
        )
        await server.start()
        try:
            await server.wait_for_termination()
        finally:
            await server.stop(grace=5)


if __name__ == "__main__":
    asyncio.run(main())
