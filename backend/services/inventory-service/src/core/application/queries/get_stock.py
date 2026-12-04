from typing import Protocol
from uuid import UUID

from contracts.inventory import StockView
from core.domain.entities.inventory import Inventory


class StockReader(Protocol):
    async def get_by_product_id(self, product_id: UUID) -> Inventory | None: ...


class GetStockQueryHandler:
    def __init__(self, reader: StockReader) -> None:
        self._reader = reader

    async def execute(self, product_id: UUID) -> StockView | None:
        inventory = await self._reader.get_by_product_id(product_id)
        if inventory is None:
            return None
        return StockView(
            product_id=inventory.id,
            quantity=inventory.quantity,
            reserved=inventory.reserved,
            available=inventory.quantity - inventory.reserved,
        )
