import asyncio
import json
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

from core.domain.value_objects.user_id import UserId
from hosts.grpc_profile import PROFILE_AUDIENCE, ProfileService
from hosts.keycloak_worker import synchronize_one
from infrastructure.db.entity_configurations.models import (
    KeycloakSyncJobModel,
    UserModel,
)
from infrastructure.db.historical_reconciliation import SqlHistoricalReconciliations
from infrastructure.db.keycloak_links import bind_profile
from infrastructure.db.unit_of_work import SqlIdentityUnitOfWork
from infrastructure.keycloak.admin import KeycloakAdmin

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


@pytest.mark.usefixtures("profile_schema")
async def test_lifecycle_retries_and_revokes_before_queued_reactivation(
    db_engine: AsyncEngine,
) -> None:
    buyer, subject, client, offline = (uuid.uuid4() for _ in range(4))
    issuer = "https://keycloak.example.test/realms/productsflow"
    sessions = async_sessionmaker(db_engine, expire_on_commit=False)
    async with sessions.begin() as session:
        await session.execute(
            insert(UserModel).values(
                id=buyer,
                email=f"{buyer}@example.test",
                password_hash="test",
                role="user",
            )
        )
        await bind_profile(session, issuer, subject, buyer)

    for active in (False, True):
        async with sessions() as session:
            uow = SqlIdentityUnitOfWork(session)
            async with uow:
                domain = await uow.users.get_by_id(UserId.create(buyer))
                assert domain is not None
                changed = domain.activate() if active else domain.deactivate()
                assert changed.is_ok
                await uow.users.save(domain)
                await uow.commit()

    valid_binding = False
    effects: list[str] = []

    def keycloak(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "test-admin-bearer"})
        if path.endswith(str(subject)) and request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "id": str(subject),
                    "enabled": True,
                    "attributes": {
                        "pf_user_id": [str(buyer if valid_binding else client)]
                    },
                },
            )
        if request.method == "PUT":
            effects.append(
                "enable" if json.loads(request.content)["enabled"] else "disable"
            )
            return httpx.Response(204)
        if path.endswith("/logout"):
            effects.append("logout")
            return httpx.Response(204)
        if path.endswith("/consents"):
            return httpx.Response(
                200,
                json=[
                    {
                        "additionalGrants": [
                            {"key": "Offline Token", "client": str(client)}
                        ]
                    }
                ],
            )
        if path.endswith(f"/offline-sessions/{client}"):
            return httpx.Response(
                200, json=[{"userId": str(subject), "id": str(offline)}]
            )
        if request.method == "DELETE":
            assert path.endswith(f"/sessions/{offline}")
            assert request.url.params["isOffline"] == "true"
            effects.append("offline_session_removed")
            return httpx.Response(204)
        pytest.fail(f"Unexpected Keycloak route {request.method} {path}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(keycloak)) as http:
        admin = KeycloakAdmin(
            http,
            issuer=issuer,
            client="test-service-account",
            secret="test-secret",
            production=True,
        )
        assert await synchronize_one(sessions, admin)
        assert effects == []
        async with sessions.begin() as session:
            job = await session.get(KeycloakSyncJobModel, buyer)
            assert job is not None
            assert job.desired_enabled and job.revoke_pending and job.attempts == 1
            assert job.last_failure == "binding_mismatch"
            assert job.completed_at is None
            job.next_attempt_at = datetime.now(UTC) - timedelta(seconds=5)

        valid_binding = True
        assert await synchronize_one(sessions, admin)
        assert effects == ["disable", "logout", "offline_session_removed", "enable"]
        assert not await synchronize_one(sessions, admin)
        async with sessions() as session:
            job = await session.get(KeycloakSyncJobModel, buyer)
            assert job is not None
            assert job.completed_at is not None and not job.revoke_pending
            assert job.last_failure is None


@pytest.mark.usefixtures("profile_schema")
async def test_historical_reconciliation_retries_and_respects_reactivation(
    db_engine: AsyncEngine,
) -> None:
    actor_id, old_user, restored_user = (uuid.uuid4() for _ in range(3))
    issuer = "https://keycloak.example.test/realms/productsflow"
    sessions = async_sessionmaker(db_engine, expire_on_commit=False)
    async with sessions.begin() as session:
        await session.execute(
            insert(UserModel),
            [
                {
                    "id": user_id,
                    "email": f"{user_id}@example.test",
                    "password_hash": "test",
                    "role": "admin" if user_id == actor_id else "user",
                    "is_active": user_id == actor_id,
                }
                for user_id in (actor_id, old_user, restored_user)
            ],
        )
        await bind_profile(session, issuer, old_user, old_user)
        await bind_profile(session, issuer, restored_user, restored_user)

    async def enqueue() -> list[uuid.UUID]:
        async with sessions.begin() as session:
            ids = await SqlHistoricalReconciliations(session, issuer).enqueue(
                actor_id, 100
            )
            assert ids is not None
            return ids

    first, second = await asyncio.gather(enqueue(), enqueue())
    assert len(first + second) == 2
    async with sessions() as session:
        reports = {}
        for operation_id in first + second:
            report = await SqlHistoricalReconciliations(session, issuer).get(
                operation_id
            )
            assert report is not None
            reports[report.user_id] = report.id

    async with sessions() as session:
        uow = SqlIdentityUnitOfWork(session)
        async with uow:
            restored = await uow.users.get_by_id(UserId.create(restored_user))
            assert restored is not None and restored.activate().is_ok
            await uow.users.save(restored)
            await uow.commit()

    async with sessions.begin() as session:
        report = await SqlHistoricalReconciliations(session, issuer).get(
            reports[restored_user]
        )
        assert report is not None and report.status == "superseded"
        job = await session.get(KeycloakSyncJobModel, restored_user)
        assert job is not None and job.desired_enabled and job.revoke_pending
        historical_job = await session.get(KeycloakSyncJobModel, old_user)
        assert historical_job is not None
        historical_job.next_attempt_at = datetime.now(UTC) - timedelta(minutes=10)

    available = False
    effects: list[str] = []

    def keycloak(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/token"):
            assert b"scope=kc-admin-api" in request.content
            return (
                httpx.Response(200, json={"access_token": "test-token"})
                if available
                else httpx.Response(503)
            )
        if path.endswith(str(old_user)) and request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "id": str(old_user),
                    "enabled": True,
                    "attributes": {"pf_user_id": [str(old_user)]},
                },
            )
        if request.method == "PUT":
            assert json.loads(request.content)["enabled"] is False
            effects.append("disable")
            return httpx.Response(204)
        if path.endswith("/logout"):
            effects.append("logout")
            return httpx.Response(204)
        assert path.endswith("/consents")
        return httpx.Response(200, json=[])

    async with httpx.AsyncClient(transport=httpx.MockTransport(keycloak)) as http:
        admin = KeycloakAdmin(
            http,
            issuer=issuer,
            client="test-client",
            secret="test-secret",
            production=True,
        )
        assert await synchronize_one(sessions, admin)
        async with sessions.begin() as session:
            live_job = await session.get(KeycloakSyncJobModel, restored_user)
            historical_job = await session.get(KeycloakSyncJobModel, old_user)
            assert live_job is not None and live_job.attempts == 1
            assert historical_job is not None and historical_job.attempts == 0
            live_job.next_attempt_at = datetime.now(UTC) + timedelta(hours=1)

        assert await synchronize_one(sessions, admin)
        assert not await synchronize_one(sessions, admin)
        assert effects == [] and await enqueue() == []
        async with sessions.begin() as session:
            report = await SqlHistoricalReconciliations(session, issuer).get(
                reports[old_user]
            )
            assert (
                report is not None
                and report.status == "retrying"
                and report.last_failure
            )
            job = await session.get(KeycloakSyncJobModel, old_user)
            assert job is not None
            job.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)

        available = True
        assert await synchronize_one(sessions, admin)
        assert effects == ["disable", "logout"] and await enqueue() == []
        async with sessions() as session:
            report = await SqlHistoricalReconciliations(session, issuer).get(
                reports[old_user]
            )
            assert report is not None and report.status == "revoked"
            assert report.completed_at is not None and report.last_failure is None
