from uuid import UUID

from kernel_domain.result import Result

from contracts.inventory import InventoryView
from core.domain.errors import InventoryErrors
from core.domain.unit_of_work import InventoryUnitOfWork


class InitializeInventoryCommandHandler:
    def __init__(self, uow: InventoryUnitOfWork) -> None:
        self._uow = uow

    async def execute(self, product_id: UUID) -> Result[InventoryView]:
        if not product_id.int:
            return Result[InventoryView].fail(InventoryErrors.invalid_product_id())

        async with self._uow:
            await self._uow.inventory.create_zero(product_id)
            current = await self._uow.inventory.get_by_product_id(product_id)
            await self._uow.commit()

        return Result[InventoryView].ok(
            InventoryView(product_id, current.quantity if current else 0)
        )
