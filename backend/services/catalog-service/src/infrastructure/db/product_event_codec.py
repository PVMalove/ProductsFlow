"""Catalog SQL Server event JSON, shared by both persistence adapters."""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import simplejson
from kernel_domain.domain_event import DomainEvent
from kernel_platform.event_sourcing import EventStream, PendingEvent
from pydantic import BaseModel, ConfigDict, Field, JsonValue
from pydantic.alias_generators import to_camel

from core.domain.entities.product import Product
from core.domain.events.product_domain_event import (
    ProductActivated,
    ProductCreated,
    ProductDeactivated,
    ProductDeleted,
    ProductEvent,
    ProductImported,
    ProductSnapshotEvent,
    ProductUpdated,
)
from core.domain.events.product_event_type import ProductEventType
from core.domain.value_objects.product_id import ProductId

AGGREGATE_TYPE = "Product"

_SNAPSHOTS = {
    ProductEventType.CREATED.wire_name: ProductCreated,
    ProductEventType.IMPORTED.wire_name: ProductImported,
    ProductEventType.UPDATED.wire_name: ProductUpdated,
    ProductEventType.ACTIVATED.wire_name: ProductActivated,
    ProductEventType.DEACTIVATED.wire_name: ProductDeactivated,
}


class _Snapshot(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel)

    id: UUID
    name: str
    description: str
    price: Decimal = Field(ge=0, allow_inf_nan=False)
    category: str
    user_id: UUID
    is_active: bool = Field(strict=True)
    search_revision: int = Field(ge=1, le=2**31 - 1, strict=True)
    created_at: datetime


class _EventData(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel)

    schema_version: int = Field(strict=True)
    user_id: UUID
    search_revision: int = Field(ge=1, le=2**31 - 1, strict=True)
    state: _Snapshot | None


def encode_product_event(
    event: DomainEvent,
    *,
    actor_id: UUID | None = None,
    trace_context: str | None = None,
) -> PendingEvent:
    if not isinstance(event, (ProductSnapshotEvent, ProductDeleted)):
        raise ValueError("Unsupported Product event")
    state: dict[str, JsonValue | Decimal] | None = None
    if isinstance(event, ProductSnapshotEvent):
        state = {
            "id": str(event.product_id.value),
            "name": event.name,
            "description": event.description,
            "price": event.price,
            "category": event.category,
            "userId": str(event.user_id),
            "isActive": event.is_active,
            "searchRevision": event.search_revision,
            "createdAt": event.created_at.replace(tzinfo=UTC).isoformat()
            if event.created_at.tzinfo is None
            else event.created_at.isoformat(),
        }
    return PendingEvent(
        event.id,
        event.event_type,
        simplejson.dumps(
            {
                "schemaVersion": 1,
                "userId": str(event.user_id),
                "searchRevision": event.search_revision,
                "state": state,
            },
            allow_nan=False,
        ),
        event.occurred_on_utc,
        actor_id,
        trace_context,
    )


def restore_product(stream: EventStream) -> Product:
    if stream.id.aggregate_type != AGGREGATE_TYPE:
        raise ValueError("A Product stream is required")
    product_id = ProductId.create(stream.id.aggregate_id)
    return Product.from_history(
        tuple(
            _decode_product_event(product_id, record.event) for record in stream.events
        )
    )


def _decode_product_event(product_id: ProductId, event: PendingEvent) -> ProductEvent:
    data = _EventData.model_validate(simplejson.loads(event.data, use_decimal=True))
    if data.schema_version != 1:
        raise ValueError("Unsupported Product event schema")
    state = data.state
    if event.event_type == ProductEventType.DELETED.wire_name:
        if state is not None:
            raise ValueError("Deleted Product event must be a tombstone")
        return ProductDeleted(
            product_id=product_id,
            user_id=data.user_id,
            search_revision=data.search_revision,
            id=event.event_id,
            occurred_on_utc=event.occurred_at,
        )
    event_class = _SNAPSHOTS.get(event.event_type)
    if event_class is None or state is None:
        raise ValueError("Unknown Product event or missing snapshot")
    if (
        state.id != product_id.value
        or state.user_id != data.user_id
        or state.search_revision != data.search_revision
        or state.created_at.utcoffset() is None
    ):
        raise ValueError("Product event and snapshot metadata differ")
    return event_class(
        product_id=product_id,
        user_id=data.user_id,
        search_revision=data.search_revision,
        id=event.event_id,
        occurred_on_utc=event.occurred_at,
        name=state.name,
        description=state.description,
        category=state.category,
        price=state.price,
        is_active=state.is_active,
        created_at=state.created_at.astimezone(UTC).replace(tzinfo=None),
    )
