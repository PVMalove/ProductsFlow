"""Framework-independent контракт вывода для команд/запросов cart
(ADR 0002) — application-хендлеры возвращают его, HTTP только сериализует."""

import uuid
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class CartLineView:
    id: uuid.UUID
    product_id: uuid.UUID
    quantity: int
    added_at: datetime


@dataclass(frozen=True)
class CartView:
    lines: list[CartLineView]

    @classmethod
    def empty(cls) -> "CartView":
        # D3: корзина без строки в БД возвращает пустой CartView, без
        # побочного эффекта записи.
        return cls(lines=[])
