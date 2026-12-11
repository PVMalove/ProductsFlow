from typing import Protocol

from persistence_postgres.unit_of_work import UnitOfWork

from core.domain.repositories import TicketRepository


class SupportUnitOfWork(UnitOfWork, Protocol):
    tickets: TicketRepository
