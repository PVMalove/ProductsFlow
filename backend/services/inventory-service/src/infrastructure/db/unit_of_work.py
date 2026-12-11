"""Реализация транзакционной границы inventory на SQLAlchemy."""

from persistence_postgres.unit_of_work import SqlAlchemyUnitOfWork
from sqlalchemy.ext.asyncio import AsyncSession

from core.domain.repositories import InventoryRepository
from core.domain.unit_of_work import InventoryUnitOfWork
from infrastructure.db.inventory_repository import (
    InventoryRepository as SqlInventoryRepository,
)


class SqlInventoryUnitOfWork(SqlAlchemyUnitOfWork):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)
        self.inventory: InventoryRepository = SqlInventoryRepository(session)


_inventory_unit_of_work_implementation: type[InventoryUnitOfWork] = (
    SqlInventoryUnitOfWork
)
