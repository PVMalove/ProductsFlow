"""Framework-independent контракт вывода для команд/запросов payment
(ADR 0002) — application-хендлеры возвращают его, HTTP только сериализует."""

import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class PaymentAuthorizationView:
    id: uuid.UUID
    idempotency_key: str
    amount: int
    payment_method_token: str
    status: str
