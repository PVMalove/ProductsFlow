"""HTTP-контрактные тесты для identity-service."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
import pytest_asyncio
from dependency_injector import providers
from kernel_platform.owner_barrier import REQUEST_EVENT, OwnerBarrier, OwnerBarrierProof
from persistence_postgres.outbox.models import Base, OutboxMessage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from core.container import Container, build_container
from core.domain.role import Role
from core.domain.value_objects.user_id import UserId
from hosts.http_api.main import create_app
from hosts.keycloak_worker import reactivate_one
from infrastructure.db.audit import UserAuditLog
from infrastructure.db.deactivation import acknowledge_catalog, acknowledge_keycloak
from infrastructure.db.entity_configurations.models import (
    ReactivationOperationModel,
    UserModel,
)
from infrastructure.db.keycloak_links import bind_profile
from infrastructure.db.unit_of_work import SqlIdentityUnitOfWork
from infrastructure.db.user_repository import UserRepository
from infrastructure.keycloak.admin import KeycloakAdmin
from infrastructure.security.tokens import create_access_token
from settings import settings
from tests.unit.keygen import write_rsa_key_file

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest.fixture
def api_key_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    key_path = tmp_path / "identity-api.pem"
    write_rsa_key_file(key_path)
    monkeypatch.setattr(settings, "identity_jwt_private_key_path", str(key_path))
    return key_path


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def _api_schema(db_engine: AsyncEngine) -> AsyncIterator[None]:
    async with db_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield
    finally:
        async with db_engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)


@pytest.fixture
def identity_container(
    db_session: AsyncSession, api_key_path: Path, _api_schema: None
) -> Container:
    assert api_key_path.is_file()

    @asynccontextmanager
    async def sessionmaker() -> AsyncIterator[AsyncSession]:
        yield db_session

    graph = build_container(settings)
    graph.sessionmaker.override(providers.Object(sessionmaker))
    return graph


@pytest_asyncio.fixture
async def identity_api_client(
    identity_container: Container,
) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app(identity_container))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://identity"
    ) as client:
        yield client


async def test_identity_http_flow_covers_auth_users_and_audit(
    identity_api_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    client = identity_api_client

    registered = await client.post(
        "/api/v1/auth/register",
        json={"email": "user@example.com", "password": "Password1"},
    )
    assert registered.status_code == 201
    user = registered.json()["data"]
    assert registered.json()["meta"] == {}
    assert UUID(user["id"])
    assert user["email"] == "user@example.com"
    assert user["role"] == "user"
    assert user["is_active"] is True

    login = await client.post(
        "/api/v1/auth/login",
        data={"username": "user@example.com", "password": "Password1"},
    )
    assert login.status_code == 200
    user_token = login.json()["access_token"]
    assert UUID(jwt.decode(user_token, options={"verify_signature": False})["sub"])

    authorized = {"Authorization": f"Bearer {user_token}"}
    me = await client.get("/api/v1/users/me", headers=authorized)
    assert me.status_code == 200
    assert me.json()["data"]["id"] == user["id"]

    profile_v2 = await client.get("/api/v2/users/me", headers=authorized)
    assert profile_v2.status_code == 200
    assert profile_v2.json() == me.json()["data"]
    assert profile_v2.headers["cache-control"] == "no-store"

    for headers in ({}, {"Authorization": "Bearer invalid"}):
        invalid_profile = await client.get("/api/v2/users/me", headers=headers)
        assert invalid_profile.status_code == 401
        assert invalid_profile.headers["content-type"] == "application/problem+json"
        assert invalid_profile.headers["www-authenticate"] == "Bearer"
        assert (
            invalid_profile.json()["request_id"]
            == invalid_profile.headers["x-request-id"]
        )

    spec_v1 = await client.get("/openapi.json")
    spec_v2 = await client.get("/api/v2/identity/openapi.json")
    assert "/api/v2/users/me" not in spec_v1.json()["paths"]
    assert set(spec_v2.json()["paths"]) == {
        "/api/v2/users/me",
        "/api/v2/keycloak/reconciliations/historical-deactivations",
        "/api/v2/keycloak/reconciliations/{operation_id}",
        "/api/v2/users/{user_id}/deactivate",
        "/api/v2/users/{user_id}/deactivation-operations/{operation_id}",
        "/api/v2/users/{user_id}/activate",
        "/api/v2/users/{user_id}/reactivation-operations/{operation_id}",
    }

    changed = await client.patch(
        "/api/v1/users/me/password",
        headers=authorized,
        json={"old_password": "Password1", "new_password": "NewPassword2"},
    )
    assert changed.status_code == 200
    assert changed.json()["data"]["id"] == user["id"]
    bad_login = await client.post(
        "/api/v1/auth/login",
        data={"username": "user@example.com", "password": "Password1"},
    )
    assert bad_login.status_code == 401

    admin_registration = await client.post(
        "/api/v1/auth/register",
        json={"email": "admin@example.com", "password": "AdminPass1"},
    )
    assert admin_registration.status_code == 201
    admin_id = UUID(admin_registration.json()["data"]["id"])
    admin = await UserRepository(db_session).get_by_id(UserId.create(admin_id))
    assert admin is not None
    admin.role = Role.ADMIN
    uow = SqlIdentityUnitOfWork(db_session)
    async with uow:
        await uow.users.save(admin)
        await uow.commit()

    admin_login = await client.post(
        "/api/v1/auth/login",
        data={"username": "admin@example.com", "password": "AdminPass1"},
    )
    assert admin_login.status_code == 200
    admin_token = admin_login.json()["access_token"]
    admin_headers = {"Authorization": f"Bearer {admin_token}"}

    deactivated = await client.patch(
        f"/api/v1/users/{user['id']}/deactivate", headers=admin_headers
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["data"]["is_active"] is False
    denied_me = await client.get("/api/v1/users/me", headers=authorized)
    assert denied_me.status_code == 403
    assert denied_me.json()["error"]["code"] == "FORBIDDEN"

    activated = await client.patch(
        f"/api/v1/users/{user['id']}/activate", headers=admin_headers
    )
    assert activated.status_code == 200
    assert activated.json()["data"]["is_active"] is True

    listing = await client.get("/api/v1/users/", headers=admin_headers)
    assert listing.status_code == 200
    assert {item["email"] for item in listing.json()["data"]} == {
        "user@example.com",
        "admin@example.com",
    }

    forbidden_listing = await client.get("/api/v1/users/", headers=authorized)
    assert forbidden_listing.status_code == 403
    assert forbidden_listing.json()["error"]["code"] == "FORBIDDEN"

    own_audit = await client.get("/api/v1/users/me/audit", headers=authorized)
    assert own_audit.status_code == 200
    assert own_audit.json()["meta"] == {}
    assert [entry["action"] for entry in own_audit.json()["data"]] == [
        "registered",
        "password_changed",
        "deactivated",
        "activated",
    ]

    target_audit = await client.get(
        f"/api/v1/users/{user['id']}/audit", headers=admin_headers
    )
    assert target_audit.status_code == 200
    assert len(target_audit.json()["data"]) == 4

    missing_target_audit = await client.get(
        f"/api/v1/users/{UUID(int=0)}/audit", headers=admin_headers
    )
    assert missing_target_audit.status_code == 404
    assert missing_target_audit.json()["error"]["code"] == "user_not_found"

    global_audit = await client.get(
        "/api/v1/users/audit?page_index=1&page_size=2", headers=admin_headers
    )
    assert global_audit.status_code == 200
    assert global_audit.json()["meta"]["total"] == 6
    assert global_audit.json()["meta"]["total_pages"] == 3

    self_deactivation = await client.patch(
        f"/api/v1/users/{admin_id}/deactivate", headers=admin_headers
    )
    assert self_deactivation.status_code == 403
    assert self_deactivation.json()["error"]["code"] == "cannot_deactivate_self"


async def test_self_delete_tombstones_the_account_and_revokes_the_old_token(
    identity_api_client: httpx.AsyncClient,
) -> None:
    client = identity_api_client

    registered = await client.post(
        "/api/v1/auth/register",
        json={"email": "deleteme@example.com", "password": "Password1"},
    )
    assert registered.status_code == 201
    user_id = registered.json()["data"]["id"]

    login = await client.post(
        "/api/v1/auth/login",
        data={"username": "deleteme@example.com", "password": "Password1"},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]
    authorized = {"Authorization": f"Bearer {token}"}

    deleted = await client.delete("/api/v1/users/me", headers=authorized)
    assert deleted.status_code == 200
    assert deleted.json() == {"data": None, "meta": {}}

    denied_me = await client.get("/api/v1/users/me", headers=authorized)
    assert denied_me.status_code == 403
    assert denied_me.json()["error"]["code"] == "FORBIDDEN"

    relogin = await client.post(
        "/api/v1/auth/login",
        data={"username": "deleteme@example.com", "password": "Password1"},
    )
    assert relogin.status_code == 401

    reregistered = await client.post(
        "/api/v1/auth/register",
        json={"email": "deleteme@example.com", "password": "Password2"},
    )
    assert reregistered.status_code == 201
    assert reregistered.json()["data"]["id"] != user_id

    second_delete = await client.delete("/api/v1/users/me", headers=authorized)
    assert second_delete.status_code == 403


async def test_v2_deactivation_waits_for_the_matching_catalog_barrier(
    identity_api_client: httpx.AsyncClient,
    db_session: AsyncSession,
    identity_container: Container,
) -> None:
    identity_container.config.identity_owner_barrier_key_file.override(
        "test-configured"
    )
    admin = uuid4()
    db_session.add(
        UserModel(
            id=admin,
            email="admin-barrier@example.test",
            password_hash="unused",
            role="admin",
            is_active=True,
            is_deleted=False,
        )
    )
    await db_session.commit()
    auth = {"Authorization": "Bearer " + create_access_token(admin)}
    created = await identity_api_client.post(
        "/api/v1/auth/register",
        json={"email": "barrier-user@example.com", "password": "TestPassword1"},
    )
    assert created.status_code == 201, created.text
    user_id = UUID(created.json()["data"]["id"])
    await bind_profile(db_session, "https://identity.test/realms/pf", uuid4(), user_id)
    request = await identity_api_client.patch(
        f"/api/v2/users/{user_id}/deactivate", headers=auth
    )
    assert request.status_code == 202, request.text
    location = request.headers["location"]
    operation_id = UUID(request.json()["operation_id"])
    request_message = await db_session.scalar(
        select(OutboxMessage).where(
            OutboxMessage.event_type == REQUEST_EVENT,
            OutboxMessage.aggregate_id == user_id,
        )
    )
    assert request_message and request_message.payload["operation_id"] == str(
        operation_id
    )

    candidate = OwnerBarrier(user_id, operation_id, request_message.id)
    proof = OwnerBarrierProof(b"a" * 32)
    wrong = OwnerBarrier(user_id, operation_id, request_message.id + 1)
    assert not proof.verify(wrong, proof.sign(candidate))
    await acknowledge_catalog(db_session, wrong)
    assert (await identity_api_client.get(location, headers=auth)).json()[
        "status"
    ] == "pending"

    await acknowledge_catalog(db_session, candidate)
    await acknowledge_catalog(db_session, candidate)
    assert (await identity_api_client.get(location, headers=auth)).json()[
        "status"
    ] == "pending"
    await acknowledge_keycloak(db_session, user_id)
    response = await identity_api_client.get(location, headers=auth)
    assert response.status_code == 200
    assert response.json()["status"] == "completed"
    assert response.headers["cache-control"] == "no-store"


async def test_historical_reconciliation_api_batches_and_audits_only_eligible_users(
    identity_api_client: httpx.AsyncClient,
    db_session: AsyncSession,
    identity_container: Container,
) -> None:
    issuer = "https://identity.test/realms/pf"
    admin, live, inactive, deleted, foreign, unlinked = [uuid4() for _ in range(6)]
    for user_id in (admin, live, inactive, deleted, foreign, unlinked):
        db_session.add(
            UserModel(
                id=user_id,
                email=f"{user_id}@example.test",
                password_hash="unused",
                role="admin" if user_id == admin else "user",
                is_active=user_id in (admin, live),
                is_deleted=user_id == deleted,
            )
        )
    await db_session.flush()
    for user_id in (live, inactive, deleted, foreign):
        await bind_profile(
            db_session,
            issuer + "/other" if user_id == foreign else issuer,
            uuid4(),
            user_id,
        )
    await db_session.commit()

    path = "/api/v2/keycloak/reconciliations"
    batch_url = path + "/historical-deactivations"
    admin_headers = {"Authorization": "Bearer " + create_access_token(admin)}
    user_headers = {"Authorization": "Bearer " + create_access_token(live)}
    client = identity_api_client

    assert (await client.post(batch_url, headers=user_headers)).status_code == 403
    identity_container.config.identity_keycloak_admin_client.override("worker")
    identity_container.config.identity_profile_keycloak_issuer.override("")
    assert (await client.post(batch_url, headers=admin_headers)).status_code == 503
    identity_container.config.identity_profile_keycloak_issuer.override(issuer)
    bad_limit = await client.post(batch_url + "?limit=501", headers=admin_headers)
    assert bad_limit.status_code == 400
    assert bad_limit.json()["code"] == "invalid_reconciliation_limit"

    users: set[UUID] = set()
    for _ in range(2):
        accepted = await client.post(batch_url + "?limit=1", headers=admin_headers)
        assert accepted.status_code == 202
        assert accepted.headers["cache-control"] == "no-store"
        assert accepted.json()["enqueued_count"] == 1
        (operation_id,) = accepted.json()["reconciliation_ids"]
        status_url = f"{path}/{operation_id}"
        report = await client.get(status_url, headers=admin_headers)
        assert report.status_code == 200
        assert report.headers["cache-control"] == "no-store"
        assert report.json()["status"] == "pending"
        assert report.json()["last_failure"] is None
        assert (await client.get(status_url, headers=user_headers)).status_code == 403
        users.add(UUID(report.json()["user_id"]))
    assert users == {inactive, deleted}
    duplicate = await client.post(batch_url, headers=admin_headers)
    assert duplicate.json() == {"enqueued_count": 0, "reconciliation_ids": []}
    assert (
        await client.get(f"{path}/{uuid4()}", headers=admin_headers)
    ).status_code == 404

    audit = await db_session.scalars(
        select(UserAuditLog).where(
            UserAuditLog.actor_user_id == admin,
            UserAuditLog.action == "keycloak_reconciliation_requested",
        )
    )
    assert sorted(row.user_id for row in audit) == sorted(users)


async def test_keycloak_reactivation_waits_for_verified_enable(
    identity_api_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    admin_id, user_id, subject = uuid4(), uuid4(), uuid4()
    issuer = "https://identity.test/realms/pf"
    db_session.add_all(
        [
            UserModel(
                id=admin_id,
                email=f"{admin_id}@example.test",
                password_hash="unusable",
                role="admin",
                is_active=True,
            ),
            UserModel(
                id=user_id,
                email=f"{user_id}@example.test",
                password_hash="unusable",
                role="user",
                is_active=False,
            ),
        ]
    )
    await db_session.flush()
    await bind_profile(db_session, issuer, subject, user_id)
    await db_session.commit()
    headers = {"Authorization": "Bearer " + create_access_token(admin_id)}
    route = f"/api/v2/users/{user_id}/activate"
    first = await identity_api_client.patch(route, headers=headers)
    assert first.status_code == 202, first.text
    repeated = await identity_api_client.patch(route, headers=headers)
    assert repeated.json()["operation_id"] == first.json()["operation_id"]
    blocked = await identity_api_client.patch(
        f"/api/v1/users/{user_id}/activate", headers=headers
    )
    assert blocked.status_code == 409
    await db_session.rollback()

    valid_binding = False
    enabled = False
    enable_calls = 0

    def keycloak(request: httpx.Request) -> httpx.Response:
        nonlocal enabled, enable_calls
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "test-token"})
        assert request.url.path.endswith(f"/users/{subject}")
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "id": str(subject),
                    "enabled": enabled,
                    "attributes": {
                        "pf_user_id": [str(user_id if valid_binding else uuid4())]
                    },
                },
            )
        assert request.method == "PUT"
        assert request.content == b'{"enabled":true}'
        enabled = True
        enable_calls += 1
        return httpx.Response(204)

    sessions = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(keycloak)) as http:
        admin = KeycloakAdmin(
            http, issuer=issuer, client="test", secret="test", production=True
        )
        assert await reactivate_one(sessions, admin)
        assert not enabled
        pending = await identity_api_client.get(
            first.headers["location"], headers=headers
        )
        assert pending.status_code == 200
        assert pending.json()["keycloak_failure"] == "binding_mismatch"
        operation = await db_session.get(
            ReactivationOperationModel, UUID(first.json()["operation_id"])
        )
        assert operation is not None
        operation.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        account = await db_session.get(UserModel, user_id, populate_existing=True)
        assert account is not None and not account.is_active
        assert not await db_session.scalar(
            select(OutboxMessage.id).where(
                OutboxMessage.aggregate_id == user_id,
                OutboxMessage.event_type == "user.activated.v1",
            )
        )
        await db_session.commit()
        valid_binding = True
        assert await reactivate_one(sessions, admin)
        assert not await reactivate_one(sessions, admin)

    assert enabled and enable_calls == 1
    completed = await identity_api_client.get(
        first.headers["location"], headers=headers
    )
    assert completed.status_code == 200
    assert completed.json()["status"] == "completed"
    account = await db_session.get(UserModel, user_id, populate_existing=True)
    assert (
        account is not None
        and account.is_active
        and account.pending_reactivation_id is None
    )
    payload = await db_session.scalar(
        select(OutboxMessage.payload).where(
            OutboxMessage.aggregate_id == user_id,
            OutboxMessage.event_type == "user.activated.v1",
        )
    )
    assert (
        payload is not None and payload["operation_id"] == first.json()["operation_id"]
    )
