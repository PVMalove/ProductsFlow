from datetime import UTC, datetime
from uuid import uuid4

import pytest

from core.application.inventory_projection import InvalidProjection, project_inventory


def test_stock_version_precedes_outbox_id_and_preserves_reserved_quantity() -> None:
    product_id = uuid4()
    now = datetime(2026, 1, 1, tzinfo=UTC)
    projection = project_inventory(
        "inventory.adjusted.v1",
        {
            "product_id": str(product_id),
            "quantity_after": 8,
            "reserved_after": 3,
            "projection_version": 42,
            "outbox_id": 15,
        },
        now,
    )
    assert projection is not None and projection.kind == "stock"
    assert projection.document == {
        "_id": str(product_id),
        "quantity": 8,
        "reserved": 3,
        "available": 5,
        "projection_version": 42,
        "updated_at_utc": now,
    }
    with pytest.raises(InvalidProjection, match="invalid_stock_projection"):
        project_inventory(
            "inventory.adjusted.v1", {"quantity_after": 2, "reserved_after": 3}, now
        )


def test_reservation_maps_expiration_and_unavailable_lines() -> None:
    product_id, order_id = uuid4(), uuid4()
    now = datetime(2026, 1, 1, tzinfo=UTC)
    projection = project_inventory(
        "inventory.released.v1",
        {
            "order_id": str(order_id),
            "reason": "expired",
            "released_lines": [{"product_id": str(product_id), "quantity": 3}],
            "outbox_id": 7,
        },
        now,
    )
    assert projection is not None and projection.kind == "reservation"
    assert projection.document["status"] == "expired"
    assert projection.document["projection_version"] == 7
    assert projection.document["lines"] == [
        {"product_id": str(product_id), "requested_quantity": 3, "status": "confirmed"}
    ]
