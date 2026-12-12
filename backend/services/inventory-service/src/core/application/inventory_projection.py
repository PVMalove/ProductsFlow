"""Project the Inventory Kafka contract into stock and reservation snapshots."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from contracts.inventory import ReservationProjectionView, StockProjectionView
from contracts.stock_events import STOCK_UPDATED

type Document = dict[str, object]
type ProjectionKind = Literal["stock", "reservation"]


class InventoryProjectionStore(Protocol):
    async def upsert(self, projection: InventoryProjection) -> None: ...


class InventoryProjectionReader(Protocol):
    async def get_stock(self, product_id: UUID) -> StockProjectionView | None: ...
    async def get_reservation(
        self, order_id: UUID
    ) -> ReservationProjectionView | None: ...


@dataclass(frozen=True)
class InventoryProjection:
    kind: ProjectionKind
    document: Document


class InvalidProjection(ValueError):
    """The event cannot produce a valid read-model document."""


_STOCK = "inventory.adjusted.v1"
_RESERVATION_SNAPSHOT = "inventory.reservation_snapshot.v1"
_RESERVATION_STATUS = {
    "inventory.reserved.v1": "active",
    "inventory.allocated.v1": "allocated",
    "inventory.released.v1": "released",
}
_LINE_FIELDS = (
    ("confirmed_lines", "quantity", "confirmed"),
    ("allocated_lines", "quantity", "confirmed"),
    ("released_lines", "quantity", "confirmed"),
    ("unavailable_lines", "requested_quantity", "unavailable"),
)


def _identifier(payload: Document, key: str) -> str:
    value = payload.get(key)
    if isinstance(value, str):
        try:
            identifier = UUID(value)
            if identifier.int:
                return str(identifier)
        except ValueError:
            pass
    raise InvalidProjection(f"invalid_{key}")


def _integer(value: object, field: str) -> int:
    if type(value) is not int or not 0 <= value < 2**31:
        raise InvalidProjection(f"invalid_{field}")
    return value


def _version(payload: Document, occurred_at: datetime) -> int:
    for field in ("projection_version", "outbox_id"):
        value = payload.get(field)
        if type(value) is int and 0 < value < 2**63:
            return value
    return max(0, int(occurred_at.timestamp() * 1_000))


def _lines(payload: Document) -> list[Document]:
    lines: list[Document] = []
    for source, quantity_field, status in _LINE_FIELDS:
        if source not in payload:
            continue
        raw = payload[source]
        if not isinstance(raw, list):
            raise InvalidProjection("invalid_reservation_lines")
        for item in raw:
            if not isinstance(item, dict):
                raise InvalidProjection("invalid_reservation_line")
            lines.append(
                {
                    "product_id": _identifier(item, "product_id"),
                    "requested_quantity": _integer(
                        item.get(quantity_field), quantity_field
                    ),
                    "status": status,
                }
            )
    return lines


def project_inventory(
    event_type: str, payload: Document, occurred_at: datetime
) -> InventoryProjection | None:
    common: Document = {
        "updated_at_utc": occurred_at,
        "projection_version": _version(payload, occurred_at),
    }
    if event_type in (_STOCK, STOCK_UPDATED):
        if event_type == STOCK_UPDATED:
            reserved = _integer(payload.get("reserved_stock"), "reserved_stock")
            available = _integer(payload.get("available_stock"), "available_stock")
            quantity = _integer(reserved + available, "quantity")
        else:
            quantity = _integer(payload.get("quantity_after"), "quantity_after")
            reserved = _integer(
                payload.get("reserved_after", payload.get("reserved", 0)), "reserved"
            )
        if reserved > quantity:
            raise InvalidProjection("invalid_stock_projection")
        return InventoryProjection(
            "stock",
            common
            | {
                "_id": _identifier(payload, "product_id"),
                "quantity": quantity,
                "reserved": reserved,
                "available": quantity - reserved,
            },
        )

    status = _RESERVATION_STATUS.get(event_type)
    if event_type == _RESERVATION_SNAPSHOT:
        snapshot_status = payload.get("status")
        if not isinstance(snapshot_status, str) or snapshot_status not in {
            "active",
            "allocated",
            "released",
            "expired",
        }:
            raise InvalidProjection("invalid_reservation_status")
        status = snapshot_status
    if status is None:
        return None
    if status == "released" and payload.get("reason") == "expired":
        status = "expired"
    expiration = payload.get("expires_at")
    try:
        expires_at = (
            datetime.fromisoformat(expiration)
            if isinstance(expiration, str)
            else occurred_at
        )
        if expires_at.utcoffset() is None:
            raise ValueError
    except ValueError as exc:
        raise InvalidProjection("invalid_expires_at") from exc
    return InventoryProjection(
        "reservation",
        common
        | {
            "_id": _identifier(payload, "order_id"),
            "status": status,
            "expires_at_utc": expires_at,
            "lines": _lines(payload),
        },
    )
