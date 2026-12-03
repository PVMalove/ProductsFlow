"""Framework-independent контракт вывода для команд inventory (ADR 0002) —
application-хендлеры возвращают его, HTTP только сериализует."""

import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class InventoryView:
    product_id: uuid.UUID
    quantity: int
