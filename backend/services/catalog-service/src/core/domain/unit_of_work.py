"""Транзакционный контракт catalog (ADR 0006)."""

from typing import Protocol

from persistence_postgres.unit_of_work import UnitOfWork

from core.domain.repositories import ProductRepository


class CatalogUnitOfWork(UnitOfWork, Protocol):
    products: ProductRepository
