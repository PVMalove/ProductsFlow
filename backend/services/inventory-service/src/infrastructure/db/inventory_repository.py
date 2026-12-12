import uuid
from datetime import UTC, datetime

from kernel_domain.result import Result
from observability_core.trace_context import serialize_trace_context
from persistence_postgres.outbox.drain import drain_events_to_outbox
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from contracts.stock_events import STOCK_UPDATED
from core.domain.entities.inventory import Inventory
from core.domain.repositories import (
    InventoryRepository as InventoryRepositoryPort,
)
from infrastructure.db.entity_configurations.models import InventoryModel


def _to_domain(row: InventoryModel) -> Inventory:
    return Inventory.reconstitute(
        row.product_id, quantity=row.quantity, reserved=row.reserved
    )


class InventoryRepository:
    """CRUD для `Inventory` (issue #367). Мутирующие методы дренируют
    доменные события в outbox в точке мутации; фиксация транзакции
    принадлежит `InventoryUnitOfWork` (ADR 0006) — этот адаптер никогда не
    коммитит самостоятельно."""

    def __init__(
        self, session: AsyncSession, *, read_engine: AsyncEngine | None = None
    ) -> None:
        self.session = session
        self._read_engine = read_engine

    async def get_by_product_id(self, product_id: uuid.UUID) -> Inventory | None:
        if self._read_engine is None:
            row = await self.session.get(InventoryModel, product_id)
        else:
            row = await self.session.scalar(
                select(InventoryModel).where(InventoryModel.product_id == product_id),
                bind_arguments={"bind": self._read_engine.sync_engine},
            )
        return _to_domain(row) if row is not None else None

    async def create_zero(self, product_id: uuid.UUID) -> bool:
        inventory = Inventory.create_zero(product_id)
        version = await self.session.scalar(
            pg_insert(InventoryModel)
            .values(product_id=inventory.id, quantity=inventory.quantity)
            .on_conflict_do_nothing(index_elements=[InventoryModel.product_id])
            .returning(InventoryModel.version)
        )
        if version is None:
            return False
        self._stage_stock_snapshot(inventory, version)
        return True

    async def adjust(
        self, product_id: uuid.UUID, delta: int, *, reason: str
    ) -> Result[Inventory] | None:
        row = await self._lock(product_id)
        if row is None:
            return None

        inventory = _to_domain(row)
        result = inventory.adjust(delta)
        if result.is_err:
            return Result[Inventory].fail(result.error)

        row.quantity = inventory.quantity
        row.pending_audit_reason = reason
        row.version += 1
        await drain_events_to_outbox(
            self.session,
            inventory,
            payload_metadata={"projection_version": row.version},
        )
        self._stage_stock_snapshot(inventory, row.version)
        return Result[Inventory].ok(inventory)

    async def reserve(
        self, product_id: uuid.UUID, quantity: int
    ) -> Result[Inventory] | None:
        row = await self._lock(product_id)
        if row is None:
            return None

        inventory = _to_domain(row)
        result = inventory.reserve(quantity)
        if result.is_err:
            return Result[Inventory].fail(result.error)

        row.reserved = inventory.reserved
        row.version += 1
        self._stage_stock_snapshot(inventory, row.version)
        return Result[Inventory].ok(inventory)

    async def release(
        self, product_id: uuid.UUID, quantity: int
    ) -> Result[Inventory] | None:
        row = await self._lock(product_id)
        if row is None:
            return None

        inventory = _to_domain(row)
        result = inventory.release(quantity)
        if result.is_err:
            return Result[Inventory].fail(result.error)

        row.reserved = inventory.reserved
        row.version += 1
        self._stage_stock_snapshot(inventory, row.version)
        return Result[Inventory].ok(inventory)

    async def _lock(self, product_id: uuid.UUID) -> InventoryModel | None:
        return await self.session.scalar(
            select(InventoryModel)
            .where(InventoryModel.product_id == product_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    def _stage_stock_snapshot(self, inventory: Inventory, version: int) -> None:
        self.session.add(
            OutboxMessage(
                aggregate_type="Inventory",
                aggregate_id=inventory.id,
                event_type=STOCK_UPDATED,
                payload={
                    "product_id": str(inventory.id),
                    "available_stock": inventory.quantity - inventory.reserved,
                    "reserved_stock": inventory.reserved,
                    "projection_version": version,
                },
                occurred_at=datetime.now(UTC),
                trace_context=serialize_trace_context(),
            )
        )


# Статическая структурная проверка: mypy убеждается, что конкретная
# реализация удовлетворяет каждую операцию, требуемую доменным контрактом
# репозитория.
_inventory_repository_implementation: type[InventoryRepositoryPort] = (
    InventoryRepository
)
