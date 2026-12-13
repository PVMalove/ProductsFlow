"""Persist intake requests and signal worker polling after commit."""

import asyncio
from uuid import UUID

from kernel_domain.errors import Error
from kernel_domain.result import Result
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.intake import IntakeView
from infrastructure.audio.storage import AudioStorage, AudioStorageError
from infrastructure.db.entity_configurations.models import IntakeRow
from infrastructure.db.intakes import IntakeConflict, accept


def _view(row: IntakeRow) -> IntakeView:
    return IntakeView(
        id=row.id,
        status=row.status,
        ticket_id=row.ticket_id,
        failure_code=row.failure_code,
    )


class SqlSupportIntake:
    def __init__(
        self,
        session: AsyncSession,
        storage: AudioStorage | None,
        redis: Redis | None,
        stream: str,
    ) -> None:
        self._session = session
        self._storage = storage
        self._redis = redis
        self._stream = stream

    async def _wake(self, intake_id: UUID) -> None:
        if self._redis is not None:
            try:
                async with asyncio.timeout(0.5):
                    await self._redis.xadd(
                        self._stream, {"id": str(intake_id)}, maxlen=4096
                    )
            except RedisError, TimeoutError:
                pass

    async def get(self, intake_id: UUID, author_id: UUID) -> IntakeView | None:
        row = await self._session.scalar(
            select(IntakeRow).where(
                IntakeRow.id == intake_id, IntakeRow.user_id == author_id
            )
        )
        return _view(row) if row is not None else None

    async def accept(
        self,
        *,
        author_id: UUID,
        request_key: UUID,
        subject: str,
        body: str | None,
        audio: bytes | None,
    ) -> Result[IntakeView]:
        if audio is not None and self._storage is None:
            return Result[IntakeView].fail(
                Error.failure("intakes_unavailable", "Приём аудио недоступен")
            )
        try:
            row = await accept(
                self._session,
                user_id=author_id,
                request_key=request_key,
                subject=subject,
                body=body,
                audio=audio,
            )
        except IntakeConflict:
            await self._session.rollback()
            return Result[IntakeView].fail(
                Error.conflict("idempotency_key_conflict", "Ключ уже использован")
            )

        view = _view(row)
        await self._session.commit()
        if audio is None:
            await self._wake(view.id)
        elif view.status == "uploading":
            try:
                view = await self._upload(view.id, audio)
            except AudioStorageError, TimeoutError:
                return Result[IntakeView].fail(
                    Error.failure(
                        "audio_storage_unavailable", "Хранилище аудио недоступно"
                    )
                )
            await self._wake(view.id)
        return Result[IntakeView].ok(view)

    async def _upload(self, intake_id: UUID, audio: bytes) -> IntakeView:
        assert self._storage is not None
        # Wait for object storage while the intake is locked. A retry cannot
        # recreate an object that a worker already processed and cleaned up.
        async with self._session.begin():
            row = await self._session.get(
                IntakeRow, intake_id, with_for_update=True, populate_existing=True
            )
            assert row is not None
            if row.status == "uploading":
                async with asyncio.timeout(20):
                    await self._storage.put(intake_id, audio)
                row.status = "queued"
            return _view(row)
