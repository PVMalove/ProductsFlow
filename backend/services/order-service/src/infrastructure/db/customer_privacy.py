"""Персистентный барьер между checkout и удалением аккаунта."""

from hashlib import sha256
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from infrastructure.db.entity_configurations.models import (
    DeletedCustomerModel,
    IdempotencyKeyModel,
)


class SqlCustomerPrivacyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _lock_customer(self, customer_id: UUID) -> bytes:
        key = sha256(
            b"productsflow:order:deleted-customer:" + customer_id.bytes
        ).digest()
        lock_key = int.from_bytes(key[:8], "big", signed=True)
        await self._session.execute(select(func.pg_advisory_xact_lock(lock_key)))
        return key

    async def allow_checkout(self, customer_id: UUID) -> bool:
        key = await self._lock_customer(customer_id)
        return await self._session.get(DeletedCustomerModel, key) is None

    async def record_deletion(self, customer_id: UUID) -> bool:
        key = await self._lock_customer(customer_id)
        inserted = await self._session.scalar(
            insert(DeletedCustomerModel)
            .values(customer_key=key)
            .on_conflict_do_nothing()
            .returning(DeletedCustomerModel.customer_key)
        )
        return inserted is not None

    async def forget_checkout_keys(self, customer_id: UUID) -> None:
        await self._session.execute(
            delete(IdempotencyKeyModel).where(
                IdempotencyKeyModel.user_id == customer_id
            )
        )
