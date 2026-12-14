import asyncio
import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.domain.entities.ticket import Ticket
from infrastructure.audio.storage import AudioStorage, AudioStorageError
from infrastructure.db import telegram_receipts
from infrastructure.db.entity_configurations.models import IntakeRow
from infrastructure.db.ticket_repository import TicketRepository
from infrastructure.db.user_projection import UserProjectionRow

_MAX_ATTEMPTS = 3


class IntakeConflict(Exception):
    pass


@dataclass(frozen=True)
class Claim:
    intake_id: UUID
    lease: UUID
    telegram_file_id: str | None
    attempts: int


def _now() -> datetime:
    return datetime.now(UTC)


async def accept(
    session: AsyncSession,
    *,
    user_id: UUID,
    request_key: UUID,
    subject: str,
    body: str | None = None,
    audio: bytes | None = None,
) -> IntakeRow:
    raw = audio if audio is not None else (body or "").encode()
    fingerprint = hashlib.sha256(
        (b"voice" if audio is not None else b"text")
        + b"\0"
        + subject.encode()
        + b"\0"
        + raw
    ).hexdigest()
    await session.execute(
        insert(IntakeRow)
        .values(
            id=uuid4(),
            user_id=user_id,
            request_key=request_key,
            subject=subject,
            fingerprint=fingerprint,
            body=body,
            is_voice=audio is not None,
            status="uploading" if audio is not None else "queued",
        )
        .on_conflict_do_nothing(
            index_elements=[IntakeRow.user_id, IntakeRow.request_key]
        )
    )
    row = await session.scalar(
        select(IntakeRow).where(
            IntakeRow.user_id == user_id, IntakeRow.request_key == request_key
        )
    )
    assert row is not None
    if row.fingerprint != fingerprint:
        raise IntakeConflict
    return row


async def accept_telegram_voice(
    session: AsyncSession, *, user_id: UUID, update_id: int, chat_id: int, file_id: str
) -> None:
    key = uuid5(NAMESPACE_URL, f"productsflow:telegram-voice:{update_id}")
    await session.execute(
        insert(IntakeRow)
        .values(
            id=uuid4(),
            user_id=user_id,
            request_key=key,
            fingerprint=hashlib.sha256(file_id.encode()).hexdigest(),
            subject="Голосовое обращение из Telegram",
            is_voice=True,
            status="queued",
            telegram_file_id=file_id,
            telegram_chat_id=chat_id,
        )
        .on_conflict_do_nothing(
            index_elements=[IntakeRow.user_id, IntakeRow.request_key]
        )
    )


async def claim_voice(sessions: async_sessionmaker[AsyncSession]) -> Claim | None:
    async with sessions.begin() as session:
        row = await session.scalar(
            select(IntakeRow)
            .where(
                IntakeRow.status.in_(("queued", "processing")),
                IntakeRow.is_voice.is_(True),
                IntakeRow.body.is_(None),
                IntakeRow.next_attempt_at <= func.now(),
            )
            .order_by(IntakeRow.next_attempt_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is None:
            return None
        lease = uuid4()
        row.lease = lease
        row.status = "processing"
        row.attempts += 1
        row.next_attempt_at = _now() + timedelta(seconds=180)
        return Claim(row.id, lease, row.telegram_file_id, row.attempts)


async def finish_voice(
    sessions: async_sessionmaker[AsyncSession],
    work: Claim,
    transcript: str | None,
    *,
    retry: bool,
) -> bool:
    async with sessions.begin() as session:
        row = await session.get(IntakeRow, work.intake_id, with_for_update=True)
        if row is None or row.lease != work.lease or row.status != "processing":
            return False
        row.lease = None
        if retry and work.attempts < _MAX_ATTEMPTS:
            row.status = "queued"
            row.next_attempt_at = _now() + timedelta(
                seconds=5 * 2 ** (work.attempts - 1)
            )
        elif transcript is None or retry:
            await _finalize(session, row, None, retry=retry)
        else:
            row.body = transcript
            row.status = "queued"
            row.next_attempt_at = _now()
    return True


async def create_ready_ticket(
    sessions: async_sessionmaker[AsyncSession],
) -> bool | None:
    async with sessions.begin() as session:
        row = await session.scalar(
            select(IntakeRow)
            .where(
                IntakeRow.status.in_(("queued", "processing")),
                IntakeRow.body.is_not(None),
                IntakeRow.next_attempt_at <= func.now(),
            )
            .order_by(IntakeRow.next_attempt_at, IntakeRow.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is None:
            return None
        return await _finalize(session, row, row.body, retry=False)


async def _finalize(
    session: AsyncSession,
    row: IntakeRow,
    transcript: str | None,
    *,
    retry: bool,
) -> bool:
    user = await session.scalar(
        select(UserProjectionRow)
        .where(UserProjectionRow.user_id == row.user_id)
        .with_for_update(read=True)
    )
    if user is None or not user.is_active or user.deleted:
        row.status = "failed"
        row.failure_code = "author_inactive"
    elif transcript is None:
        row.status = "failed"
        row.failure_code = "transcription_unavailable" if retry else "invalid_audio"
    else:
        ticket = Ticket.create(
            author_id=row.user_id, subject=row.subject, first_message=transcript
        )
        if ticket.is_err:
            row.status = "failed"
            row.failure_code = "invalid_intake"
        else:
            await TicketRepository(session).create(ticket.value)
            row.ticket_id = ticket.value.id.value
            row.status = "created"
    if (
        row.telegram_chat_id is not None
        and user
        and user.is_active
        and not user.deleted
    ):
        telegram_receipts.enqueue(
            session,
            user_id=row.user_id,
            chat_id=row.telegram_chat_id,
            ticket_id=row.ticket_id,
        )
    row.lease = None
    row.telegram_chat_id = None
    row.body = None
    row.cleanup_pending = row.is_voice and row.telegram_file_id is None
    row.telegram_file_id = None
    row.next_attempt_at = _now()
    return row.ticket_id is not None


async def clean_audio(
    sessions: async_sessionmaker[AsyncSession],
    storage: AudioStorage,
) -> None:
    async with sessions.begin() as session:
        row = await session.scalar(
            select(IntakeRow)
            .where(
                IntakeRow.cleanup_pending.is_(True),
                IntakeRow.next_attempt_at <= func.now(),
            )
            .order_by(IntakeRow.next_attempt_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is not None:
            try:
                async with asyncio.timeout(5):
                    await storage.delete(row.id)
                row.cleanup_pending = False
            except AudioStorageError, TimeoutError:
                row.next_attempt_at = _now() + timedelta(minutes=1)


async def expire_uploads(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions.begin() as session:
        await session.execute(
            update(IntakeRow)
            .where(
                IntakeRow.status == "uploading",
                IntakeRow.created_at < _now() - timedelta(hours=1),
            )
            .values(
                status="failed", failure_code="upload_expired", cleanup_pending=True
            )
        )
