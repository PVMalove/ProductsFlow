from typing import Annotated

from fastapi import Depends

from core.application.commands import AdjustInventoryStockCommandHandler
from core.application.queries.get_stock import GetStockQueryHandler
from core.domain.unit_of_work import InventoryUnitOfWork
from hosts.http_api.session import DbSessionDI, ReadSessionDI
from infrastructure.db.inventory_repository import InventoryRepository
from infrastructure.db.unit_of_work import SqlInventoryUnitOfWork


def get_inventory_uow(session: DbSessionDI) -> InventoryUnitOfWork:
    return SqlInventoryUnitOfWork(session)


InventoryUnitOfWorkDI = Annotated[InventoryUnitOfWork, Depends(get_inventory_uow)]


def get_adjust_inventory_stock_handler(
    uow: InventoryUnitOfWorkDI,
) -> AdjustInventoryStockCommandHandler:
    return AdjustInventoryStockCommandHandler(uow)


AdjustInventoryStockDI = Annotated[
    AdjustInventoryStockCommandHandler, Depends(get_adjust_inventory_stock_handler)
]


def get_stock_handler(session: ReadSessionDI) -> GetStockQueryHandler:
    return GetStockQueryHandler(InventoryRepository(session))


GetStockDI = Annotated[GetStockQueryHandler, Depends(get_stock_handler)]


__all__ = [
    "AdjustInventoryStockDI",
    "InventoryUnitOfWorkDI",
    "get_adjust_inventory_stock_handler",
    "get_inventory_uow",
]
