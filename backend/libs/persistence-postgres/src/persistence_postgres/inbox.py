from contextlib import AbstractAsyncContextManager

from kernel_platform.command_envelope import Command
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from persistence_postgres.outbox.models import InboxMessage


class PostgresCommandTransaction:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    def begin(self) -> AbstractAsyncContextManager[AsyncSession]:
        return self._sessions.begin()

    async def claim(
        self, session: AsyncSession, command: Command, trace_context: str | None
    ) -> bool:
        claimed = await session.scalar(
            insert(InboxMessage)
            .values(
                command_id=command.command_id,
                command_type=command.command_type,
                causation_id=command.causation_id,
                correlation_id=command.correlation_id,
                trace_context=trace_context,
            )
            .on_conflict_do_nothing(index_elements=[InboxMessage.command_id])
            .returning(InboxMessage.command_id)
        )
        return claimed is not None
