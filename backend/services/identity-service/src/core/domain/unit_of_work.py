"""Транзакционный контракт identity (ADR 0006)."""

from typing import Protocol

from persistence_postgres.unit_of_work import UnitOfWork

from core.domain.repositories import UserRepository


class IdentityUnitOfWork(UnitOfWork, Protocol):
    users: UserRepository
