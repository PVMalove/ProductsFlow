import json
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from kernel_platform.event_sourcing import (
    EventStream,
    EventStreamId,
    PendingEvent,
    RecordedEvent,
)

from core.domain.entities.product import Product
from core.domain.events.product_event_type import ProductEventType
from infrastructure.db.product_event_codec import encode_product_event, restore_product

_PRODUCT_ID = UUID("10000000-0000-0000-0000-000000000001")
_OWNER_ID = UUID("10000000-0000-0000-0000-000000000002")
_TIMESTAMP = datetime(2026, 12, 12, tzinfo=UTC)
_STREAM_ID = EventStreamId("Product", _PRODUCT_ID)

# Event-store JSON names and timestamp shape are from the C# SQL Server codec.
_INITIAL_STATE = {
    "id": str(_PRODUCT_ID),
    "name": "Example",
    "description": "",
    "price": 19.95,
    "category": "Products",
    "userId": str(_OWNER_ID),
    "isActive": True,
    "searchRevision": 1,
    "createdAt": "2026-12-12T00:00:00+00:00",
}
_CREATED_DATA = {
    "schemaVersion": 1,
    "userId": str(_OWNER_ID),
    "searchRevision": 1,
    "state": _INITIAL_STATE,
}


def _created_record() -> PendingEvent:
    return PendingEvent(
        uuid4(),
        ProductEventType.CREATED.wire_name,
        json.dumps(_CREATED_DATA),
        _TIMESTAMP,
    )


def test_product_codec_matches_sqlserver_event_shape() -> None:
    record = _created_record()
    product = restore_product(EventStream(_STREAM_ID, 1, (RecordedEvent(1, record),)))
    assert (product.name, product.price, product.search_revision) == (
        "Example",
        Decimal("19.95"),
        1,
    )
    assert not product.pull_events()

    assert product.deactivate().is_ok
    encoded = encode_product_event(product.pull_events()[0], actor_id=_OWNER_ID)
    assert encoded.actor_id == _OWNER_ID
    assert encoded.event_type == ProductEventType.DEACTIVATED.wire_name
    assert json.loads(encoded.data) == {
        **_CREATED_DATA,
        "searchRevision": 2,
        "state": {**_INITIAL_STATE, "searchRevision": 2, "isActive": False},
    }


def test_product_replay_validates_event_identity_and_transition() -> None:
    record = _created_record()
    product = restore_product(EventStream(_STREAM_ID, 1, (RecordedEvent(1, record),)))
    assert product.update(name="Updated product").is_ok
    changed = encode_product_event(product.pull_events()[0])
    duplicated = replace(changed, event_id=record.event_id)
    with pytest.raises(ValueError, match="duplicate"):
        restore_product(
            EventStream(
                _STREAM_ID, 2, (RecordedEvent(1, record), RecordedEvent(2, duplicated))
            )
        )
    wrong_type = replace(changed, event_type=ProductEventType.DEACTIVATED.wire_name)
    with pytest.raises(ValueError, match="activity"):
        restore_product(
            EventStream(
                _STREAM_ID, 2, (RecordedEvent(1, record), RecordedEvent(2, wrong_type))
            )
        )


def test_product_from_history_requires_an_initial_event() -> None:
    with pytest.raises(ValueError, match="creation or import"):
        Product.from_history(())


def test_product_codec_preserves_decimal_price_during_unrelated_changes() -> None:
    price = Decimal("9012345678901234.57")
    record = _created_record()
    record = replace(record, data=record.data.replace("19.95", str(price)))
    created = RecordedEvent(1, record)
    product = restore_product(EventStream(_STREAM_ID, 1, (created,)))
    assert product.price == price
    assert product.update(name="Renamed product").is_ok
    assert product.deactivate().is_ok
    changes = tuple(
        RecordedEvent(version, encode_product_event(event))
        for version, event in enumerate(product.pull_events(), start=2)
    )

    for change in changes:
        snapshot = json.loads(change.event.data, parse_float=Decimal)["state"]
        assert snapshot["price"] == price
    restored = restore_product(EventStream(_STREAM_ID, 3, (created, *changes)))
    assert restored.price == price
    assert restored.name == "Renamed product"
    assert not restored.is_active
