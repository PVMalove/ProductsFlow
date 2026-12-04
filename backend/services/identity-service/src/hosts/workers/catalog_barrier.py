import json
from uuid import UUID

from aio_pika.abc import AbstractIncomingMessage
from kernel_platform.owner_barrier import (
    CONFIRMATION_EVENT,
    OwnerBarrier,
    OwnerBarrierProof,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from infrastructure.db.deactivation import acknowledge_catalog


async def apply_catalog_confirmation(
    sessions: async_sessionmaker[AsyncSession],
    proof: OwnerBarrierProof,
    message: AbstractIncomingMessage,
) -> None:
    if (message.type or message.routing_key) != CONFIRMATION_EVENT or not (
        0 < len(message.body) <= 2048
    ):
        raise ValueError("Invalid owner barrier confirmation")
    try:
        payload = json.loads(message.body)
        confirmation = OwnerBarrier(
            UUID(payload["user_id"]),
            UUID(payload["operation_id"]),
            payload["identity_version"],
        )
        signature = payload["proof"]
        if not isinstance(signature, str) or not proof.verify(confirmation, signature):
            raise ValueError
    except TypeError, AttributeError, KeyError, ValueError, RecursionError:
        raise ValueError("Invalid owner barrier confirmation") from None
    async with sessions.begin() as session:
        await acknowledge_catalog(session, confirmation)
