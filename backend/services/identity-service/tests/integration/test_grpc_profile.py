import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import grpc
import httpx
import jwt
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from kernel_platform.grpc_contracts import identity_profile_pb2 as messages
from kernel_platform.grpc_contracts import identity_profile_pb2_grpc as services
from kernel_platform.outbox.models import Base
from kernel_platform.security.identity_client import IdentityClient
from sqlalchemy import delete, insert, update
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from hosts.grpc_profile import PROFILE_AUDIENCE, ProfileService
from infrastructure.db.entity_configurations.models import UserModel
from infrastructure.db.keycloak_links import bind_profile

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest_asyncio.fixture(loop_scope="session")
async def profile_schema(db_engine: AsyncEngine) -> AsyncIterator[None]:
    async with db_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield
    finally:
        async with db_engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)


@pytest.mark.usefixtures("profile_schema")
async def test_profile_requires_delegated_token_and_reads_current_database_state(
    db_engine: AsyncEngine,
) -> None:
    owner, subject = uuid.uuid4(), uuid.uuid4()
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)
    public["kid"] = "test-signing-key"
    issuer = "https://identity.example.test/realms/test"

    def bearer(**overrides: object) -> tuple[tuple[str, str], ...]:
        claims = {
            "iss": issuer,
            "aud": PROFILE_AUDIENCE,
            "sub": str(subject),
            "pf_user_id": str(owner),
            "azp": "storefront-profile",
            "exp": datetime.now(UTC) + timedelta(minutes=1),
            "role": "user",
        }
        token = jwt.encode(
            claims | overrides,
            private,
            algorithm="RS256",
            headers={"kid": public["kid"]},
        )
        return (("authorization", "Bearer " + token),)

    sessions = async_sessionmaker(db_engine)
    async with sessions.begin() as session:
        await session.execute(
            insert(UserModel).values(
                id=owner,
                email=f"{owner}@example.test",
                password_hash="unused",
                role="admin",
            )
        )
        await bind_profile(session, issuer, subject, owner)
        await bind_profile(session, issuer, subject, owner)
        with pytest.raises(ValueError, match="already linked"):
            await bind_profile(session, issuer, uuid.uuid4(), owner)
    try:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"keys": [public]}),
            )
        ) as http:
            verifier = IdentityClient(
                http,
                jwks_path=issuer + "/protocol/openid-connect/certs",
                issuer=issuer,
                audience=PROFILE_AUDIENCE,
                required_claims=("exp", "iss", "aud", "sub", "azp", "pf_user_id"),
            )
            server = grpc.aio.server()
            services.add_IdentityProfileServiceServicer_to_server(
                ProfileService(sessions, verifier, frozenset({"storefront-profile"})),
                server,
            )
            port = server.add_insecure_port("127.0.0.1:0")
            await server.start()
            try:
                async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
                    stub = services.IdentityProfileServiceStub(channel)
                    request = messages.GetCurrentUserProfileRequest()
                    for wrong in (
                        {"aud": "order-api"},
                        {"azp": "other-client"},
                        {"iss": "https://other.example.test"},
                    ):
                        with pytest.raises(grpc.aio.AioRpcError) as rejected:
                            await stub.GetCurrentUserProfile(
                                request, metadata=bearer(**wrong), timeout=5
                            )
                        assert rejected.value.code() is grpc.StatusCode.UNAUTHENTICATED
                    for wrong in (
                        {"sub": str(uuid.uuid4())},
                        {"pf_user_id": str(uuid.uuid4())},
                    ):
                        with pytest.raises(grpc.aio.AioRpcError) as rejected:
                            await stub.GetCurrentUserProfile(
                                request, metadata=bearer(**wrong), timeout=5
                            )
                        assert (
                            rejected.value.code() is grpc.StatusCode.PERMISSION_DENIED
                        )
                    result = await stub.GetCurrentUserProfile(
                        request, metadata=bearer(), timeout=5
                    )
                    assert result.user_id == str(owner)
                    assert result.role == "admin"
                    assert result.is_active

                    async with sessions.begin() as session:
                        await session.execute(
                            update(UserModel)
                            .where(UserModel.id == owner)
                            .values(is_active=False)
                        )
                    inactive = await stub.GetCurrentUserProfile(
                        request, metadata=bearer(), timeout=5
                    )
                    assert not inactive.is_active
            finally:
                await server.stop(grace=0)
    finally:
        async with sessions.begin() as session:
            await session.execute(delete(UserModel).where(UserModel.id == owner))
