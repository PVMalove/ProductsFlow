"""Transport-independent message contracts of the order saga."""

from dataclasses import dataclass, field
from enum import IntEnum
from typing import ClassVar
from uuid import UUID


class OrderSagaCommandKind(IntEnum):
    RESERVE_INVENTORY = 0
    AUTHORIZE_PAYMENT = 1
    ALLOCATE_INVENTORY = 2
    CAPTURE_PAYMENT = 3
    RELEASE_INVENTORY = 4
    VOID_PAYMENT = 5
    RECONCILE_CAPTURE = 6

    @property
    def contract_name(self) -> str:
        return self.name.title().replace("_", "")


class CaptureReconciliationOutcome(IntEnum):
    CAPTURED = 0
    NOT_CAPTURED = 1
    UNKNOWN = 2


@dataclass(frozen=True, slots=True)
class OrderSagaLine:
    product_id: UUID
    quantity: int
    unit_price_kopecks: int


@dataclass(frozen=True, slots=True)
class StartOrderSaga:
    correlation_id: UUID
    lines: tuple[OrderSagaLine, ...]
    payment_method_token: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class CancelOrderSaga:
    correlation_id: UUID


@dataclass(frozen=True, slots=True)
class OrderSagaTimeout:
    correlation_id: UUID
    timeout_id: UUID


@dataclass(frozen=True, slots=True)
class OrderSagaFinished:
    correlation_id: UUID
    completed: bool
    reason: str | None


@dataclass(frozen=True, slots=True)
class OrderSagaCommand:
    correlation_id: UUID
    kind: OrderSagaCommandKind
    lines: tuple[OrderSagaLine, ...] | None
    amount_kopecks: int
    payment_method_token: str | None = field(repr=False)
    authorization_id: UUID | None
    compensation_version: int = 0

    @property
    def idempotency_key(self) -> str:
        authorization = self.authorization_id.hex if self.authorization_id else ""
        return (
            f"{self.correlation_id.hex}:{self.kind.contract_name}:{authorization}:"
            f"{_release_version(self.kind, self.compensation_version)}"
        )


@dataclass(frozen=True, slots=True)
class OrderInventoryCommand:
    queue_name: ClassVar[str] = "inventory-order-saga"

    correlation_id: UUID
    kind: OrderSagaCommandKind
    lines: tuple[OrderSagaLine, ...] | None
    compensation_version: int = 0

    @property
    def idempotency_key(self) -> str:
        return (
            f"{self.correlation_id.hex}:{self.kind.contract_name}:"
            f"{_release_version(self.kind, self.compensation_version)}"
        )


def _release_version(kind: OrderSagaCommandKind, version: int) -> int:
    return version if kind is OrderSagaCommandKind.RELEASE_INVENTORY else 0


@dataclass(frozen=True, slots=True)
class OrderInventoryReserved:
    correlation_id: UUID
    confirmed_product_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class OrderInventoryAllocated:
    correlation_id: UUID


@dataclass(frozen=True, slots=True)
class OrderInventoryReleased:
    correlation_id: UUID
    compensation_version: int = 0


@dataclass(frozen=True, slots=True)
class OrderPaymentAuthorized:
    correlation_id: UUID
    authorization_id: UUID | None


@dataclass(frozen=True, slots=True)
class OrderPaymentCaptured:
    correlation_id: UUID
    authorization_id: UUID


@dataclass(frozen=True, slots=True)
class OrderPaymentVoided:
    correlation_id: UUID
    authorization_id: UUID


@dataclass(frozen=True, slots=True)
class OrderCaptureReconciled:
    correlation_id: UUID
    authorization_id: UUID
    outcome: CaptureReconciliationOutcome
