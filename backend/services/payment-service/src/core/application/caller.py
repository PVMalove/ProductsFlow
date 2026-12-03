import uuid
from dataclasses import dataclass
from typing import ClassVar

from kernel_platform.security import Actor


@dataclass(frozen=True)
class SagaCaller:
    """Внутренний вызывающий, создаваемый только адаптером команд Order."""

    id: ClassVar[str] = "order-saga"


PaymentCaller = Actor | SagaCaller


def owner_id_for(caller: PaymentCaller) -> uuid.UUID | None:
    return caller.id if isinstance(caller, Actor) else None
