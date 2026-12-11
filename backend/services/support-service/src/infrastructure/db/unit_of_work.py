from collections.abc import Awaitable, Callable

from persistence_postgres.unit_of_work import SqlAlchemyUnitOfWork
from sqlalchemy.ext.asyncio import AsyncSession

from core.domain.repositories import TicketRepository
from core.domain.unit_of_work import SupportUnitOfWork
from infrastructure.db.ticket_repository import SqlTicketRepository


class SqlSupportUnitOfWork(SqlAlchemyUnitOfWork):
    def __init__(
        self,
        session: AsyncSession,
        on_commit: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        super().__init__(session)
        self._on_commit = on_commit
        self.tickets: TicketRepository = SqlTicketRepository(session)

    async def commit(self) -> None:
        await super().commit()
        if self._on_commit is not None:
            await self._on_commit()


# Статическая структурная проверка: mypy убеждается, что конкретная
# реализация удовлетворяет каждую операцию, требуемую доменным контрактом
# UnitOfWork.
_support_unit_of_work_implementation: type[SupportUnitOfWork] = SqlSupportUnitOfWork
