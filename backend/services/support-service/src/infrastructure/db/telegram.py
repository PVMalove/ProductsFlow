import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, exists, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from core.domain.entities.ticket import Ticket
from infrastructure.db import telegram_receipts
from infrastructure.db.entity_configurations.models import (
    TelegramGrantRow,
    TelegramLinkRow,
    TelegramReceiptRow,
    TelegramUpdateRow,
)
from infrastructure.db.intakes import accept_telegram_voice
from infrastructure.db.ticket_repository import TicketRepository
from infrastructure.db.user_projection import UserProjectionRow


def _digest(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


async def issue_grant(session: AsyncSession, user_id: UUID) -> str:
    code = secrets.token_urlsafe(12)
    expires = datetime.now(UTC) + timedelta(minutes=15)
    await session.execute(
        insert(TelegramGrantRow)
        .values(user_id=user_id, code_hash=_digest(code), expires_at=expires)
        .on_conflict_do_update(
            index_elements=[TelegramGrantRow.user_id],
            set_={"code_hash": _digest(code), "expires_at": expires},
        )
    )
    return code


async def accept_update(
    session: AsyncSession,
    update_id: int,
    chat_id: int,
    *,
    body: str | None = None,
    voice_file_id: str | None = None,
) -> None:
    if body is not None:
        command, _, code = body.partition(" ")
        if command == "/start":
            body = f"/start {_digest(code.strip())}"
    await session.execute(
        insert(TelegramUpdateRow)
        .values(
            update_id=update_id, chat_id=chat_id, body=body, voice_file_id=voice_file_id
        )
        .on_conflict_do_nothing(index_elements=[TelegramUpdateRow.update_id])
    )


async def _active(session: AsyncSession, user_id: UUID) -> bool:
    user = await session.scalar(
        select(UserProjectionRow)
        .where(UserProjectionRow.user_id == user_id)
        .with_for_update(read=True)
    )
    return bool(user and user.is_active and not user.deleted)


async def _link(session: AsyncSession, chat_id: int, code: str) -> None:
    if len(code) != 64:
        return
    user_id = await session.scalar(
        delete(TelegramGrantRow)
        .where(
            TelegramGrantRow.code_hash == code,
            TelegramGrantRow.expires_at > func.now(),
        )
        .returning(TelegramGrantRow.user_id)
    )
    if user_id is None or not await _active(session, user_id):
        return
    existing = await session.get(TelegramLinkRow, chat_id)
    if existing is not None and existing.user_id != user_id:
        return

    expires = datetime.now(UTC) + timedelta(days=30)
    await session.execute(
        insert(TelegramLinkRow)
        .values(chat_id=chat_id, user_id=user_id, expires_at=expires)
        .on_conflict_do_update(
            index_elements=[TelegramLinkRow.user_id],
            set_={"chat_id": chat_id, "expires_at": expires},
        )
    )


async def _apply(session: AsyncSession, chat: int, body: str) -> bool:
    command, _, code = body.partition(" ")
    if command == "/start":
        await _link(session, chat, code.strip())
        return False
    if command.startswith("/"):
        return False
    user_id = await _bound_user(session, chat)
    if user_id is None:
        return False
    ticket = Ticket.create(
        author_id=user_id,
        subject="Обращение из Telegram",
        first_message=body,
    )
    if ticket.is_err:
        return False
    await TicketRepository(session).create(ticket.value)
    telegram_receipts.enqueue(
        session, user_id=user_id, chat_id=chat, ticket_id=ticket.value.id.value
    )
    return True


async def _bound_user(session: AsyncSession, chat: int) -> UUID | None:
    link = await session.scalar(
        select(TelegramLinkRow).where(
            TelegramLinkRow.chat_id == chat,
            TelegramLinkRow.expires_at > func.now(),
        )
    )
    if link is None or not await _active(session, link.user_id):
        return None
    return link.user_id


async def process_update(
    sessions: async_sessionmaker[AsyncSession],
) -> tuple[bool, bool]:
    earlier = aliased(TelegramUpdateRow)
    async with sessions.begin() as session:
        update = await session.scalar(
            select(TelegramUpdateRow)
            .where(
                TelegramUpdateRow.processed_at.is_(None),
                ~exists().where(
                    earlier.chat_id == TelegramUpdateRow.chat_id,
                    earlier.processed_at.is_(None),
                    earlier.update_id < TelegramUpdateRow.update_id,
                ),
            )
            .order_by(TelegramUpdateRow.update_id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if update is None:
            return False, False
        changed = bool(
            update.body and await _apply(session, update.chat_id, update.body)
        )
        if update.voice_file_id is not None:
            user_id = await _bound_user(session, update.chat_id)
            if user_id is not None:
                await accept_telegram_voice(
                    session,
                    user_id=user_id,
                    update_id=update.update_id,
                    chat_id=update.chat_id,
                    file_id=update.voice_file_id,
                )
        update.voice_file_id = None
        update.body = None
        update.processed_at = datetime.now(UTC)
        return True, changed


async def prune_updates(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions.begin() as session:
        cutoff = datetime.now(UTC) - timedelta(days=7)
        stale = (
            select(TelegramUpdateRow.update_id)
            .where(TelegramUpdateRow.processed_at < cutoff)
            .limit(500)
        )
        await session.execute(
            delete(TelegramUpdateRow).where(TelegramUpdateRow.update_id.in_(stale))
        )
        await session.execute(
            delete(TelegramReceiptRow).where(TelegramReceiptRow.created_at < cutoff)
        )
        await session.execute(
            delete(TelegramGrantRow).where(TelegramGrantRow.expires_at < func.now())
        )
        await session.execute(
            delete(TelegramLinkRow).where(TelegramLinkRow.expires_at < func.now())
        )


class SqlTelegramGrants:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def issue(self, author_id: UUID) -> str:
        code = await issue_grant(self._session, author_id)
        await self._session.commit()
        return code
