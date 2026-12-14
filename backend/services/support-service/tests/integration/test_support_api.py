"""HTTP-контрактные тесты для support-service (ADR 0002)."""

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
import pytest_asyncio
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from dependency_injector import providers
from persistence_postgres.outbox.models import Base
from redis.asyncio import Redis
from sqlalchemy import delete, insert, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus
from websockets.typing import Origin

from core.container import Container, build_container
from hosts.http_api.main import create_app
from hosts.telegram_worker import dispatch_receipt
from infrastructure.audio.storage import AudioStorage
from infrastructure.audio.transcription import Whisper
from infrastructure.db.engine import build_engine
from infrastructure.db.entity_configurations.models import (
    IntakeRow,
    TelegramGrantRow,
    TelegramLinkRow,
    TelegramReceiptRow,
    TelegramUpdateRow,
    TicketMessageModel,
    TicketModel,
)
from infrastructure.db.intakes import (
    claim_voice,
    clean_audio,
    create_ready_ticket,
    finish_voice,
)
from infrastructure.db.telegram import process_update
from infrastructure.db.user_projection import UserProjectionRow
from infrastructure.settings import settings
from infrastructure.telegram_bot import TelegramBot

pytestmark = pytest.mark.asyncio(loop_scope="session")

ISSUER = "identity-service"


@pytest.fixture(scope="module")
def _keys() -> tuple[bytes, bytes]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return private_pem, public_pem


@pytest.fixture
def support_private_key(
    _keys: tuple[bytes, bytes], monkeypatch: pytest.MonkeyPatch
) -> bytes:
    private_pem, public_pem = _keys
    monkeypatch.setattr(settings, "support_jwt_public_key", public_pem.decode())
    return private_pem


def _token(private_pem: bytes, user_id: UUID) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=1)).timestamp()),
        "iss": ISSUER,
    }
    return jwt.encode(payload, private_pem, algorithm="RS256")


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def _api_schema(db_engine: AsyncEngine) -> AsyncIterator[None]:
    async with db_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield
    finally:
        async with db_engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)


@pytest_asyncio.fixture
async def support_graph(
    db_session: AsyncSession, support_private_key: bytes, _api_schema: None
) -> Container:
    @asynccontextmanager
    async def override_db_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    graph = build_container(settings)
    graph.sessionmaker.override(providers.Object(override_db_session))
    return graph


@pytest_asyncio.fixture
async def support_api_client(
    support_graph: Container,
) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app(support_graph))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://support"
    ) as client:
        yield client


async def test_support_http_flow_covers_tickets_and_actor_states(
    support_api_client: httpx.AsyncClient,
    support_private_key: bytes,
    db_session: AsyncSession,
) -> None:
    client = support_api_client
    private_pem = support_private_key
    user_id = uuid4()
    admin_id = uuid4()

    unknown_actor = await client.get(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {_token(private_pem, user_id)}"},
    )
    assert unknown_actor.status_code == 401
    assert unknown_actor.json()["error"]["code"] == "UNAUTHORIZED"

    db_session.add(
        UserProjectionRow(
            user_id=user_id,
            role="user",
            is_active=True,
            deleted=False,
            last_applied_outbox_id=1,
        )
    )
    db_session.add(
        UserProjectionRow(
            user_id=admin_id,
            role="admin",
            is_active=True,
            deleted=False,
            last_applied_outbox_id=1,
        )
    )
    await db_session.commit()

    user_headers = {"Authorization": f"Bearer {_token(private_pem, user_id)}"}
    admin_headers = {"Authorization": f"Bearer {_token(private_pem, admin_id)}"}

    created = await client.post(
        "/api/v1/tickets",
        headers=user_headers,
        json={"subject": "Help", "first_message": "Need help"},
    )
    assert created.status_code == 201
    ticket = created.json()["data"]
    assert created.json()["meta"] == {}
    assert ticket["messages"][0]["body"] == "Need help"
    ticket_id = ticket["id"]

    listing = await client.get("/api/v1/tickets", headers=user_headers)
    assert listing.status_code == 200
    assert listing.json()["data"][0]["id"] == ticket_id
    assert "next_cursor" in listing.json()["meta"]

    detail = await client.get(f"/api/v1/tickets/{ticket_id}", headers=user_headers)
    assert detail.status_code == 200
    assert detail.json()["data"]["subject"] == "Help"
    assert detail.json()["meta"]["has_more"] is False

    admin_sees_the_ticket = await client.get(
        f"/api/v1/tickets/{ticket_id}", headers=admin_headers
    )
    assert admin_sees_the_ticket.status_code == 200

    added = await client.post(
        f"/api/v1/tickets/{ticket_id}/messages",
        headers=admin_headers,
        json={"body": "How can we help?"},
    )
    assert added.status_code == 201
    assert added.json()["data"]["status"] == "OPEN"

    changed = await client.patch(
        f"/api/v1/tickets/{ticket_id}/status",
        headers=admin_headers,
        json={"status": "IN_PROGRESS"},
    )
    assert changed.status_code == 200
    assert changed.json()["data"]["status"] == "IN_PROGRESS"

    forbidden_status_change = await client.patch(
        f"/api/v1/tickets/{ticket_id}/status",
        headers=user_headers,
        json={"status": "RESOLVED"},
    )
    assert forbidden_status_change.status_code == 403
    assert forbidden_status_change.json()["error"]["code"] == "FORBIDDEN"

    detail_after = await client.get(
        f"/api/v1/tickets/{ticket_id}", headers=user_headers
    )
    message_id = detail_after.json()["data"]["messages"][-1]["id"]

    deleted = await client.delete(
        f"/api/v1/tickets/{ticket_id}/messages/{message_id}", headers=admin_headers
    )
    assert deleted.status_code == 200
    assert deleted.json() == {"data": None, "meta": {}}

    forbidden_admin_route = await client.get(
        "/api/v1/tickets/admin", headers=user_headers
    )
    assert forbidden_admin_route.status_code == 403
    assert forbidden_admin_route.json()["error"]["code"] == "FORBIDDEN"

    admin_detail = await client.get(
        f"/api/v1/tickets/admin/{ticket_id}", headers=admin_headers
    )
    assert admin_detail.status_code == 200
    assert admin_detail.json()["data"]["id"] == ticket_id

    forbidden_admin_detail = await client.get(
        f"/api/v1/tickets/admin/{ticket_id}", headers=user_headers
    )
    assert forbidden_admin_detail.status_code == 403
    assert forbidden_admin_detail.json()["error"]["code"] == "FORBIDDEN"

    unknown_ticket = await client.get(
        f"/api/v1/tickets/{uuid4()}", headers=user_headers
    )
    assert unknown_ticket.status_code == 404
    metrics = await client.get("/metrics")
    assert metrics.status_code == 200
    assert (
        'support_cqrs_requests_total{error_type="none",handler="CreateTicketCommand",'
        'kind="command",outcome="success"} 1.0'
    ) in metrics.text
    assert (
        'support_cqrs_duration_ms_count{error_type="NotFound",handler="GetTicketDetailQuery",'
        'kind="query",outcome="failure"} 1.0'
    ) in metrics.text

    row = await db_session.get(UserProjectionRow, user_id)
    assert row is not None
    row.is_active = False
    await db_session.commit()

    deactivated = await client.get("/api/v1/tickets", headers=user_headers)
    assert deactivated.status_code == 403
    assert deactivated.json()["error"]["code"] == "FORBIDDEN"


async def test_ticket_lists_use_read_database_and_auth_uses_primary(
    support_api_client: httpx.AsyncClient,
    support_graph: Container,
    support_private_key: bytes,
    db_session: AsyncSession,
) -> None:
    user_id = uuid4()
    primary_ticket, replica_ticket = uuid4(), uuid4()
    authorization = {"Authorization": f"Bearer {_token(support_private_key, user_id)}"}
    with PostgresContainer("postgres:18.0", driver="asyncpg") as postgres:
        url = postgres.get_connection_url()
        replica_writer = build_engine(url)
        replica_reader = build_engine(url, read_only=True)
        try:
            async with replica_writer.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
                await connection.execute(
                    insert(TicketModel).values(
                        id=replica_ticket, author_id=user_id, subject="Replica ticket"
                    )
                )
                await connection.execute(
                    insert(TicketMessageModel).values(
                        id=uuid4(),
                        ticket_id=replica_ticket,
                        author_id=user_id,
                        body="Help",
                    )
                )
            support_graph.read_engine.override(providers.Object(replica_reader))
            async with replica_reader.connect() as connection:
                assert (
                    await connection.scalar(text("SHOW transaction_read_only")) == "on"
                )

            denied = await support_api_client.get(
                "/api/v1/tickets", headers=authorization
            )
            assert denied.status_code == 401

            db_session.add(
                UserProjectionRow(
                    user_id=user_id,
                    role="admin",
                    is_active=True,
                    deleted=False,
                    last_applied_outbox_id=1,
                )
            )
            db_session.add(
                TicketModel(
                    id=primary_ticket, author_id=user_id, subject="Primary ticket"
                )
            )
            await db_session.flush()
            await db_session.execute(
                insert(TicketMessageModel).values(
                    id=uuid4(), ticket_id=primary_ticket, author_id=user_id, body="Help"
                )
            )
            await db_session.flush()

            for url_path in ("/api/v1/tickets", "/api/v1/tickets/admin"):
                listing = await support_api_client.get(url_path, headers=authorization)
                assert listing.status_code == 200
                assert [item["id"] for item in listing.json()["data"]] == [
                    str(replica_ticket)
                ]

            detail = await support_api_client.get(
                f"/api/v1/tickets/{primary_ticket}", headers=authorization
            )
            assert detail.status_code == 200
        finally:
            await db_session.rollback()
            await replica_reader.dispose()
            await replica_writer.dispose()


async def test_support_board_websocket_gets_committed_redis_signals(
    db_engine: AsyncEngine,
    support_private_key: bytes,
    _api_schema: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_id, user_id = uuid4(), uuid4()
    sessions = async_sessionmaker(db_engine)
    async with sessions.begin() as session:
        session.add_all(
            [
                UserProjectionRow(
                    user_id=actor_id,
                    role=role,
                    is_active=True,
                    deleted=False,
                    last_applied_outbox_id=1,
                )
                for actor_id, role in ((admin_id, "admin"), (user_id, "user"))
            ]
        )
    try:
        with (
            DockerContainer("redis:7-alpine")
            .with_exposed_ports(6379)
            .waiting_for(
                LogMessageWaitStrategy("Ready to accept connections")
            ) as redis_container,
            socket.socket() as listener,
        ):
            redis_url = (
                f"redis://{redis_container.get_container_host_ip()}:"
                f"{redis_container.get_exposed_port(6379)}/0"
            )
            listener.bind(("127.0.0.1", 0))
            origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
            ws_url = origin.replace("http:", "ws:") + "/api/v1/support/ws"
            monkeypatch.setattr(settings, "support_public_origin", origin)
            monkeypatch.setattr(settings, "support_redis_url", redis_url)
            monkeypatch.setattr(
                settings,
                "support_database_url",
                db_engine.url.render_as_string(hide_password=False),
            )
            server = uvicorn.Server(
                uvicorn.Config(
                    create_app(), access_log=False, log_level="error", ws_max_size=4096
                )
            )
            server_task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with Redis.from_url(redis_url) as redis, asyncio.timeout(10):
                    while (
                        not server.started
                        or not (
                            await redis.pubsub_numsub(settings.support_board_channel)
                        )[0][1]
                    ):
                        await asyncio.sleep(0.05)
                async with httpx.AsyncClient(base_url=origin, timeout=5) as http:
                    admin = f"Bearer {_token(support_private_key, admin_id)}"
                    user = f"Bearer {_token(support_private_key, user_id)}"
                    session_url = "/api/v1/support/session"
                    forbidden = await http.post(
                        session_url, headers={"Authorization": user, "Origin": origin}
                    )
                    assert forbidden.status_code == 403

                    login = await http.post(
                        session_url, headers={"Authorization": admin, "Origin": origin}
                    )
                    assert login.status_code == 204
                    set_cookie = login.headers["set-cookie"].lower()
                    assert "httponly" in set_cookie and "samesite=strict" in set_cookie
                    cookie = (
                        "productsflow_support_session="
                        + http.cookies["productsflow_support_session"]
                    )
                    with pytest.raises(InvalidStatus) as rejected:
                        async with connect(
                            ws_url,
                            origin=Origin("http://attacker.invalid"),
                            additional_headers={"Cookie": cookie},
                        ):
                            pytest.fail("Foreign origin received an upgrade")
                    assert rejected.value.response.status_code == 403

                    async with connect(
                        ws_url,
                        origin=Origin(origin),
                        additional_headers={"Cookie": cookie},
                    ) as ws:
                        created = await http.post(
                            "/api/v1/tickets",
                            headers={"Authorization": user},
                            json={
                                "subject": "Board event",
                                "first_message": "Check event",
                            },
                        )
                        assert created.status_code == 201
                        signal = await asyncio.wait_for(ws.recv(), timeout=5)
                        assert json.loads(signal) == {"type": "board.changed"}
                        board = await http.get(
                            "/api/v1/support/board",
                            headers={"Sec-Fetch-Site": "same-origin"},
                        )
                        assert board.status_code == 200
                        assert created.json()["data"]["id"] in {
                            item["id"] for item in board.json()
                        }
                    logout = await http.delete(session_url, headers={"Origin": origin})
                    assert logout.status_code == 204
                    assert "productsflow_support_session" not in http.cookies
            finally:
                server.should_exit = True
                await asyncio.wait_for(server_task, timeout=10)
    finally:
        async with sessions.begin() as session:
            await session.execute(
                delete(TicketModel).where(TicketModel.author_id == user_id)
            )
            await session.execute(
                delete(UserProjectionRow).where(
                    UserProjectionRow.user_id.in_((admin_id, user_id))
                )
            )


async def test_telegram_webhook_persists_authenticated_private_text_once(
    db_engine: AsyncEngine,
    support_private_key: bytes,
    _api_schema: None,
) -> None:
    user_id = uuid4()
    chat = uuid4().int % 10**9 + 1
    first = uuid4().int % 10**9 + 1
    sessions = async_sessionmaker(db_engine, expire_on_commit=False)
    env_secret = "isolated-test-webhook-secret"
    graph = build_container(settings)
    graph.sessionmaker.override(providers.Object(sessions))
    graph.telegram_secret.override(providers.Object(env_secret))
    app = create_app(graph)
    async with sessions.begin() as session:
        session.add(
            UserProjectionRow(
                user_id=user_id,
                role="user",
                is_active=True,
                deleted=False,
                last_applied_outbox_id=1,
            )
        )

    def update(n: int, body: str, *, chat_id: int = chat) -> dict:
        return {
            "update_id": first + n,
            "message": {
                "chat": {"id": chat_id, "type": "private"},
                "from": {"id": chat_id, "username": "private-name"},
                "text": body,
            },
        }

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://support"
        ) as client:
            path = "/api/v1/support/telegram"
            token = f"Bearer {_token(support_private_key, user_id)}"
            granted = await client.post(
                path + "/grants", headers={"Authorization": token}
            )
            assert granted.status_code == 200
            assert granted.headers["cache-control"] == "no-store"
            code = granted.json()["code"]
            metrics = await client.get("/metrics")
            assert (
                'support_cqrs_requests_total{error_type="none",handler="IssueTelegramGrantCommand",'
                'kind="command",outcome="success"} 1.0'
            ) in metrics.text
            headers = {"X-Telegram-Bot-Api-Secret-Token": env_secret}
            rejected = await client.post(path + "/webhook", json=update(0, "untrusted"))
            assert rejected.status_code == 401
            oversized = await client.post(
                path + "/webhook", headers=headers, json=update(0, "x" * 65_536)
            )
            assert oversized.status_code == 413

            for data in (
                update(0, "/start " + code),
                update(1, "Need assistance"),
                update(1, "Need assistance"),
                update(2, "/start " + code, chat_id=chat + 1),
                update(3, "Unlinked request", chat_id=chat + 1),
            ):
                accepted = await client.post(
                    path + "/webhook", json=data, headers=headers
                )
                assert accepted.status_code == 200
            async with sessions() as session:
                stored = await session.get(TelegramUpdateRow, first)
                grant = await session.get(TelegramGrantRow, user_id)
                assert (
                    stored is not None
                    and stored.body is not None
                    and code not in stored.body
                )
                assert grant is not None and grant.code_hash != code

            voice = update(4, "unused")
            del voice["message"]["text"]
            voice["message"]["voice"] = {"file_id": "voice_ref_1", "duration": 3}
            for _ in range(2):
                queued = await client.post(
                    path + "/webhook", json=voice, headers=headers
                )
                assert queued.status_code == 200

        for _ in range(5):
            processed, _ = await process_update(sessions)
            assert processed
        assert await process_update(sessions) == (False, False)
        async with sessions() as session:
            messages = (
                await session.scalars(
                    select(TicketMessageModel).where(
                        TicketMessageModel.author_id == user_id
                    )
                )
            ).all()
            assert [item.body for item in messages] == ["Need assistance"]
            link = await session.get(TelegramLinkRow, chat)
            assert link is not None and link.user_id == user_id
            assert await session.get(TelegramLinkRow, chat + 1) is None
            voice_intake = await session.scalar(
                select(IntakeRow).where(IntakeRow.user_id == user_id)
            )
            assert (
                voice_intake is not None
                and voice_intake.telegram_file_id == "voice_ref_1"
            )
            assert voice_intake.status == "queued"
            stored = await session.get(TelegramUpdateRow, first + 1)
            assert (
                stored is not None
                and stored.processed_at is not None
                and stored.body is None
            )
        confirmation_calls: list[dict] = []

        def send_message(request: httpx.Request) -> httpx.Response:
            assert request.url.host == "api.telegram.org"
            assert request.url.path.endswith("/sendMessage")
            confirmation_calls.append(json.loads(request.content))
            return httpx.Response(200, json={"ok": True})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(send_message)
        ) as http:
            bot = TelegramBot(http, "123:" + "a" * 24)
            assert await dispatch_receipt(sessions, bot)
            assert not await dispatch_receipt(sessions, bot)
            assert len(confirmation_calls) == 1
            assert confirmation_calls[0]["chat_id"] == chat
            assert str(messages[0].ticket_id) in confirmation_calls[0]["text"]

            job = await claim_voice(sessions)
            assert job and job.telegram_file_id == "voice_ref_1"
            async with sessions.begin() as session:
                await session.execute(
                    delete(TelegramLinkRow).where(TelegramLinkRow.chat_id == chat)
                )
            await finish_voice(sessions, job, "Verified transcript", retry=False)
            assert await create_ready_ticket(sessions) is True
            assert await dispatch_receipt(sessions, bot)
            assert len(confirmation_calls) == 1
    finally:
        async with sessions.begin() as session:
            await session.execute(
                delete(TelegramReceiptRow).where(TelegramReceiptRow.user_id == user_id)
            )
            await session.execute(delete(IntakeRow).where(IntakeRow.user_id == user_id))
            await session.execute(
                delete(TelegramUpdateRow).where(
                    TelegramUpdateRow.update_id.between(first, first + 4)
                )
            )
            await session.execute(
                delete(TelegramLinkRow).where(TelegramLinkRow.user_id == user_id)
            )
            await session.execute(
                delete(TelegramGrantRow).where(TelegramGrantRow.user_id == user_id)
            )
            await session.execute(
                delete(TicketModel).where(TicketModel.author_id == user_id)
            )
            await session.execute(
                delete(UserProjectionRow).where(UserProjectionRow.user_id == user_id)
            )


async def test_voice_intake_is_idempotent_and_cleans_audio_after_ticket_commit(
    db_engine: AsyncEngine,
    support_private_key: bytes,
    _api_schema: None,
) -> None:
    owner, other = uuid4(), uuid4()
    sessions = async_sessionmaker(db_engine, expire_on_commit=False)
    stored: dict[UUID, bytes] = {}
    uploads = 0

    class Audio(AudioStorage):
        def __init__(self) -> None:
            pass

        async def put(self, intake_id: UUID, content: bytes) -> None:
            nonlocal uploads
            uploads += 1
            stored[intake_id] = content

        async def get(self, intake_id: UUID) -> bytes:
            return stored[intake_id]

        async def delete(self, intake_id: UUID) -> None:
            del stored[intake_id]

    storage = Audio()
    graph = build_container(settings)
    graph.sessionmaker.override(providers.Object(sessions))
    graph.audio_storage.override(providers.Object(storage))
    graph.config.support_intakes_enabled.override(True)
    app = create_app(graph)
    async with sessions.begin() as session:
        session.add_all(
            [
                UserProjectionRow(
                    user_id=actor,
                    role="user",
                    is_active=True,
                    deleted=False,
                    last_applied_outbox_id=1,
                )
                for actor in (owner, other)
            ]
        )

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://support"
        ) as client:
            path = "/api/v1/support/intakes/voice"
            headers = {
                "Authorization": f"Bearer {_token(support_private_key, owner)}",
                "X-Support-Subject": "Keyboard%20issue",
                "Idempotency-Key": str(uuid4()),
            }
            content = b"OggS test audio"
            response = await client.post(path, headers=headers, content=content)
            assert response.status_code == 202
            intake_id = UUID(response.json()["id"])
            assert response.json()["status"] == "queued"
            assert response.headers["location"].endswith(str(intake_id))
            replay = await client.post(path, headers=headers, content=content)
            assert replay.status_code == 202 and replay.json()["id"] == str(intake_id)
            assert uploads == 1
            conflict = await client.post(path, headers=headers, content=b"other audio")
            assert conflict.status_code == 409

            status_url = response.headers["location"]
            foreign = await client.get(
                status_url,
                headers={
                    "Authorization": f"Bearer {_token(support_private_key, other)}"
                },
            )
            assert foreign.status_code == 404
            metrics = await client.get("/metrics")
            assert (
                'support_cqrs_requests_total{error_type="Conflict",handler="AcceptSupportIntakeCommand",'
                'kind="command",outcome="failure"} 1.0'
            ) in metrics.text
            assert (
                'support_cqrs_requests_total{error_type="NotFound",handler="GetSupportIntakeQuery",'
                'kind="query",outcome="failure"} 1.0'
            ) in metrics.text

            work = await claim_voice(sessions)
            assert work is not None and work.intake_id == intake_id
            assert await claim_voice(sessions) is None

            def transcriber(request: httpx.Request) -> httpx.Response:
                assert request.url.path == "/transcribe"
                assert request.content == content
                return httpx.Response(200, json={"text": "The keyboard is broken."})

            async with httpx.AsyncClient(
                base_url="http://whisper", transport=httpx.MockTransport(transcriber)
            ) as http:
                transcript = await Whisper(http).transcribe(
                    await storage.get(work.intake_id)
                )
            assert await create_ready_ticket(sessions) is None
            await finish_voice(sessions, work, transcript, retry=False)
            await finish_voice(sessions, work, "late transcript", retry=False)
            assert await claim_voice(sessions) is None
            outcomes = await asyncio.gather(
                create_ready_ticket(sessions), create_ready_ticket(sessions)
            )
            assert sorted(outcome is True for outcome in outcomes) == [False, True]
            await clean_audio(sessions, storage)
            assert stored == {}
            complete = await client.get(status_url, headers=headers)
            assert (
                complete.status_code == 200 and complete.json()["status"] == "created"
            )
            message_view = await client.get(
                f"/api/v1/tickets/{complete.json()['ticket_id']}", headers=headers
            )
            assert message_view.status_code == 200
            assert "The keyboard is broken." in message_view.text
    finally:
        async with sessions.begin() as session:
            await session.execute(delete(IntakeRow).where(IntakeRow.user_id == owner))
            await session.execute(
                delete(TicketModel).where(TicketModel.author_id == owner)
            )
            await session.execute(
                delete(UserProjectionRow).where(
                    UserProjectionRow.user_id.in_((owner, other))
                )
            )


async def test_v2_ticket_and_intake_resources(
    support_api_client: httpx.AsyncClient,
    support_graph: Container,
    support_private_key: bytes,
    db_session: AsyncSession,
) -> None:
    user_id = uuid4()
    db_session.add(
        UserProjectionRow(
            user_id=user_id,
            role="user",
            is_active=True,
            deleted=False,
            last_applied_outbox_id=1,
        )
    )
    await db_session.commit()
    support_graph.config.support_intakes_enabled.override(True)
    headers = {"Authorization": f"Bearer {_token(support_private_key, user_id)}"}
    client = support_api_client
    root = "/api/v2/tickets"
    created = await client.post(
        root, headers=headers, json={"subject": "Help", "first_message": "Need help"}
    )
    assert created.status_code == 201, created.text
    assert created.headers["location"] == f"{root}/{created.json()['id']}"
    assert created.headers["cache-control"] == "no-store"
    collection = await client.get(root, headers=headers)
    assert collection.status_code == 200, collection.text
    assert collection.json()["items"][0]["id"] == created.json()["id"]
    forbidden = await client.get(f"{root}/admin", headers=headers)
    assert forbidden.status_code == 403
    assert forbidden.headers["content-type"] == "application/problem+json"

    intake = await client.post(
        "/api/v2/support/intakes/text",
        headers={**headers, "Idempotency-Key": str(uuid4())},
        json={"subject": "Help", "body": "Need help"},
    )
    assert intake.status_code == 202, intake.text
    assert (
        intake.headers["location"] == f"/api/v2/support/intakes/{intake.json()['id']}"
    )
    status = await client.get(intake.headers["location"], headers=headers)
    assert status.status_code == 200
    assert status.json()["status"] == "queued"

    schema = await client.get("/api/v2/support/openapi.json")
    assert schema.status_code == 200
    assert root in schema.json()["paths"]
    assert all(path.startswith("/api/v2/") for path in schema.json()["paths"])
