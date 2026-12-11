"""Транзакционный контракт payment (ADR 0006)."""

from typing import Protocol

from persistence_postgres.unit_of_work import UnitOfWork

from core.domain.repositories import PaymentAuthorizationRepository


class PaymentUnitOfWork(UnitOfWork, Protocol):
    payments: PaymentAuthorizationRepository
