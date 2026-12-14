"""Persist Catalog events, snapshots and outbox rows in one transaction."""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from kernel_domain.result import Result
from kernel_platform.event_sourcing import EventStreamId
from observability_core.trace_context import serialize_trace_context
from persistence_sqlserver.event_store import SqlServerEventStore
from persistence_sqlserver.messaging import SqlServerMessaging
from sqlalchemy import (
    Column,
    ColumnElement,
    delete,
    insert,
    select,
    update,
)
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection

from core.application.ports import ProductAuditAction
from core.domain.entities.product import Product
from core.domain.events.product_event_type import ProductEventType
from core.domain.value_objects.product_id import ProductId
from infrastructure.db.product_event_codec import (
    AGGREGATE_TYPE,
    encode_product_event,
    restore_product,
)
from infrastructure.sqlserver.schema import audit, products

_actions = {
    ProductEventType.CREATED.wire_name: ProductAuditAction.CREATED,
    ProductEventType.UPDATED.wire_name: ProductAuditAction.UPDATED,
    ProductEventType.ACTIVATED.wire_name: ProductAuditAction.ACTIVATED,
    ProductEventType.DEACTIVATED.wire_name: ProductAuditAction.DEACTIVATED,
    ProductEventType.DELETED.wire_name: ProductAuditAction.DELETED,
}


def _product_values(product: Product) -> dict[str, object]:
    return {
        "name": product.name,
        "description": product.description,
        "price": Decimal(str(product.price)),
        "category": product.category,
        "is_active": product.is_active,
        "search_revision": product.search_revision,
    }


class SqlServerProductStore:
    def __init__(
        self, connection: AsyncConnection, tenant: UUID | None, actor: UUID | None
    ) -> None:
        self._connection = connection
        self._tenant = tenant
        self._actor = actor
        self._events = SqlServerEventStore(connection)
        self._outbox = SqlServerMessaging(connection)

    def _scope(self, product_id: ProductId) -> ColumnElement[bool]:
        return (products.c.id == product_id.value) & tenant_scope(
            products.c.tenant_id, self._tenant
        )

    async def lock(self, product_id: ProductId) -> tuple[Product, int] | None:
        # Reserve the product projection before locking the stream head, as in C#.
        revision = await self._connection.scalar(
            select(products.c.search_revision)
            .where(self._scope(product_id))
            .with_hint(products, "WITH (UPDLOCK, ROWLOCK)", "mssql")
        )
        if revision is None:
            return None
        stream = await self._events.read(
            EventStreamId(AGGREGATE_TYPE, product_id.value), for_update=True
        )
        if stream is None:
            raise RuntimeError("Catalog product projection has no event stream")
        product = restore_product(stream)
        if product.is_deleted or product.search_revision != revision:
            raise RuntimeError("Catalog product projection and event stream diverged")
        return product, stream.version

    async def add(self, product: Product) -> Result[int]:
        result = await self._persist_events(product, 0)
        if result.is_ok:
            if result.value == 0:
                raise ValueError("A new SQL Server product requires creation events")
            await self._connection.execute(
                insert(products).values(
                    id=product.id.value,
                    tenant_id=self._tenant,
                    user_id=product.user_id,
                    created_at=product.created_at.replace(tzinfo=UTC),
                    **_product_values(product),
                )
            )
        return result

    async def save_locked(self, product: Product, version: int) -> Result[int]:
        result = await self._persist_events(product, version)
        if result.is_ok and result.value != version:
            if product.is_deleted:
                await self._connection.execute(
                    delete(products).where(self._scope(product.id))
                )
            else:
                await self._connection.execute(
                    update(products)
                    .where(self._scope(product.id))
                    .values(**_product_values(product))
                )
        return result

    async def _persist_events(self, product: Product, version: int) -> Result[int]:
        events = product.pull_events()
        if not events:
            return Result[int].ok(version)
        trace = serialize_trace_context()
        result = await self._events.append(
            EventStreamId(AGGREGATE_TYPE, product.id.value),
            version,
            tuple(
                encode_product_event(event, actor_id=self._actor, trace_context=trace)
                for event in events
            ),
        )
        if result.is_err:
            return result
        for event in events:
            action = _actions[event.event_type]
            payload = event.to_payload()
            if self._tenant is not None:
                payload["tenant_id"] = str(self._tenant)
            await self._outbox.stage(
                aggregate_type=AGGREGATE_TYPE,
                aggregate_id=product.id.value,
                event_type=event.event_type,
                payload=payload,
                occurred_at=event.occurred_on_utc,
                trace_context=trace,
            )
            await self._connection.execute(
                insert(audit).values(
                    tenant_id=self._tenant,
                    product_id=product.id.value,
                    actor_user_id=str(self._actor) if self._actor else None,
                    action=action.value,
                    description=f"{action.value}: {product.name}",
                    created_at=datetime.now(UTC),
                )
            )
        return result


def product_snapshot(row: RowMapping) -> Product:
    return Product.reconstitute(
        ProductId.create(row["id"]),
        name=row["name"],
        description=row["description"],
        price=float(row["price"]),
        category=row["category"],
        user_id=row["user_id"],
        is_active=bool(row["is_active"]),
        search_revision=row["search_revision"],
        created_at=row["created_at"].astimezone(UTC).replace(tzinfo=None),
    )


def tenant_scope(column: Column[UUID], tenant: UUID | None) -> ColumnElement[bool]:
    return column.is_(None) if tenant is None else column == tenant
