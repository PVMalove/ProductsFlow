"""Framework-independent контракт вывода для авторитетного Checkout Quote
(issue #366) — application-хендлер возвращает его, HTTP только сериализует.
Отдельный от `contracts/product.py`/`ProductView`: не меняет существующие
публичные контракты list/search/get."""

import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class CheckoutQuoteView:
    product_id: uuid.UUID
    description: str
    unit_price_kopecks: int
    quantity: int
    discount_amount: int = 0
