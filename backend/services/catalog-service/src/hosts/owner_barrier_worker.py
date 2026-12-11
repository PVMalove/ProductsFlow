import json
from datetime import UTC, datetime
from uuid import UUID

from aio_pika.abc import AbstractIncomingMessage
from kernel_platform.owner_barrier import (
    CONFIRMATION_EVENT,
    REQUEST_EVENT,
    OwnerBarrier,
    OwnerBarrierProof,
)
from observability_core.trace_context import serialize_trace_context
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from infrastructure.db.owner_read_model import (
    get_owner_read_model,
    upsert_owner_read_model,
)
from infrastructure.db.processed_messages import ProcessedMessage


async def commit_owner_barrier(
    sessions: async_sessionmaker[AsyncSession],
    proof: OwnerBarrierProof,
    message: AbstractIncomingMessage,
) -> None:
    if (message.type or message.routing_key) != REQUEST_EVENT or not (
        0 < len(message.body) <= 2048
    ):
        raise ValueError("Invalid owner barrier request")
    try:
        payload = json.loads(message.body)
        barrier = OwnerBarrier(
            UUID(payload["user_id"]),
            UUID(payload["operation_id"]),
            int(message.message_id or 0),
        )
    except TypeError, AttributeError, KeyError, ValueError, RecursionError:
        raise ValueError("Invalid owner barrier request") from None

    async with sessions.begin() as session:
        claimed = await session.scalar(
            insert(ProcessedMessage)
            .values(message_id=barrier.identity_version)
            .on_conflict_do_nothing()
            .returning(ProcessedMessage.message_id)
        )
        if claimed is None:
            return
        await upsert_owner_read_model(
            session,
            user_id=barrier.user_id,
            role=None,
            is_active=False,
            last_applied_outbox_id=barrier.identity_version,
            commit=False,
        )
        owner = await get_owner_read_model(session, barrier.user_id, for_write=True)
        if owner is None or owner.is_active:
            return

        session.add(
            OutboxMessage(
                aggregate_type="Owner",
                aggregate_id=barrier.user_id,
                event_type=CONFIRMATION_EVENT,
                payload={
                    "user_id": str(barrier.user_id),
                    "operation_id": str(barrier.operation_id),
                    "identity_version": barrier.identity_version,
                    "proof": proof.sign(barrier),
                },
                occurred_at=datetime.now(UTC),
                trace_context=serialize_trace_context(),
            )
        )
