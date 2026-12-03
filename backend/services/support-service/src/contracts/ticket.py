"""Framework-independent контракты вывода для BFF-эндпоинтов support
(ADR 0002) — application-хендлеры возвращают их, HTTP только сериализует."""

import uuid
from dataclasses import dataclass
from datetime import datetime

from contracts.ticket_status import TicketStatus


@dataclass(frozen=True)
class TicketMessageView:
    id: uuid.UUID
    author_id: uuid.UUID | None
    body: str
    created_at: datetime
    is_system: bool
    is_deleted: bool


@dataclass(frozen=True)
class TicketView:
    """Собственные поля тикета — без сообщений. Используется элементами
    списка и ответами на мутации; для деталей тикета — `TicketDetailView`."""

    id: uuid.UUID
    author_id: uuid.UUID | None
    subject: str
    status: TicketStatus
    created_at: datetime


@dataclass(frozen=True)
class TicketDetailView:
    id: uuid.UUID
    author_id: uuid.UUID | None
    subject: str
    status: TicketStatus
    created_at: datetime
    messages: list[TicketMessageView]
