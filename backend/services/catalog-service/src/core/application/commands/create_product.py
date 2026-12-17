# ruff: noqa: E501
"""Команда и handler create-product."""

import logging
from dataclasses import dataclass
from decimal import Decimal

from kernel_domain.result import Result

from contracts.product import ProductView
from core.application.errors import ProductAccessDeniedError
from core.application.ports import (
    Actor,
    IdentityGateway,
    OwnerReadModel,
    OwnerSnapshot,
)
from core.application.views import product_view
from core.domain.unit_of_work import CatalogUnitOfWork

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CreateProductCommand:
    """DTO для команды создания нового товара."""

    actor: Actor
    name: str
    description: str
    price: Decimal | float
    category: str


class CreateProductCommandHandler:
    """
    Business Logic Summary

    Context & Purpose: Создание новой карточки товара в системе.
    Validations: Проверяет наличие владельца в ReadModel, если нет - создает снимок владельца.
    Side Effects: Добавляется новая запись товара в репозиторий, возможно сохраняется OwnerSnapshot.
    """

    def __init__(
        self,
        uow: CatalogUnitOfWork,
        owner_read_model: OwnerReadModel,
        identity: IdentityGateway,
    ) -> None:
        self._uow = uow
        self._owner_read_model = owner_read_model
        self._identity = identity

    async def execute(self, command: CreateProductCommand) -> Result[ProductView]:
        async with self._uow:
            owner = await self._owner_read_model.get(command.actor.user_id)
            if owner is None:
                info = await self._identity.fetch_current_user(command.actor.token)
                if not info.is_active or info.id != command.actor.user_id:
                    raise ProductAccessDeniedError
                await self._owner_read_model.upsert(
                    OwnerSnapshot(
                        user_id=info.id,
                        role=info.role,
                        is_active=info.is_active,
                        last_applied_outbox_id=0,
                    )
                )
                owner = await self._owner_read_model.get(command.actor.user_id)
            if owner is None or not owner.is_active:
                raise ProductAccessDeniedError
            result = await self._uow.products.create(
                name=command.name,
                description=command.description,
                price=command.price,
                category=command.category,
                user_id=command.actor.user_id,
            )
            if result.is_err:
                logger.warning(
                    "Создание товара отклонено: actor=%s code=%s",
                    command.actor.user_id,
                    result.error.code,
                )
                return Result[ProductView].fail(result.error)
            await self._uow.commit()
        logger.info(
            "Товар создан: product_id=%s actor=%s",
            result.value.id.value,
            command.actor.user_id,
        )
        return Result[ProductView].ok(product_view(result.value))
