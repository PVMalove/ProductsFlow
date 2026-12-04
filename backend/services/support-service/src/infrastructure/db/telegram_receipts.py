from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from infrastructure.db.entity_configurations.models import (
    TelegramLinkRow,
    TelegramReceiptRow,
)
from infrastructure.db.user_projection import UserProjectionRow

_MAX_ATTEMPTS = 3


def enqueue(
    session: AsyncSession,
    *,
    user_id: UUID,
    chat_id: int,
    ticket_id: UUID | None,
) -> None:
    session.add(
        TelegramReceiptRow(
            id=uuid4(), user_id=user_id, chat_id=chat_id, ticket_id=ticket_id
        )
    )


async def claim(
    sessions: async_sessionmaker[AsyncSession],
) -> TelegramReceiptRow | None:
    async with sessions.begin() as session:
        row = await session.scalar(
            select(TelegramReceiptRow)
            .where(TelegramReceiptRow.available_at <= func.now())
            .order_by(TelegramReceiptRow.available_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is None:
            return None
        if row.attempts >= _MAX_ATTEMPTS:
            await session.delete(row)
            return None
        row.attempts += 1
        row.lease = uuid4()
        row.available_at = datetime.now(UTC) + timedelta(seconds=60)
        return row


async def is_current_recipient(
    sessions: async_sessionmaker[AsyncSession], receipt: TelegramReceiptRow
) -> bool:
    async with sessions() as session:
        user_id = await session.scalar(
            select(TelegramLinkRow.user_id)
            .join(
                UserProjectionRow, UserProjectionRow.user_id == TelegramLinkRow.user_id
            )
            .where(
                TelegramLinkRow.chat_id == receipt.chat_id,
                TelegramLinkRow.user_id == receipt.user_id,
                TelegramLinkRow.expires_at > func.now(),
                UserProjectionRow.is_active.is_(True),
                UserProjectionRow.deleted.is_(False),
            )
        )
        return user_id == receipt.user_id


async def finish(
    sessions: async_sessionmaker[AsyncSession],
    receipt: TelegramReceiptRow,
    *,
    delivered: bool,
) -> None:
    async with sessions.begin() as session:
        row = await session.get(TelegramReceiptRow, receipt.id, with_for_update=True)
        if row is None or row.lease != receipt.lease:
            return
        if delivered or row.attempts >= _MAX_ATTEMPTS:
            await session.delete(row)
        else:
            row.lease = None
            row.available_at = datetime.now(UTC) + timedelta(
                seconds=5 if row.attempts == 1 else 30
            )
