# ruff: noqa: E501
"""Команда и handler delete-product."""

import logging
import uuid
from dataclasses import dataclass

from kernel_domain.result import Result

from core.application.authorization import ProductAuthorizer
from core.application.errors import ProductNotFoundError
from core.application.ports import (
    Actor,
    IdentityGateway,
)
from core.domain.unit_of_work import CatalogUnitOfWork

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DeleteProductCommand:
    """DTO для команды удаления товара."""

    product_id: uuid.UUID
    actor: Actor


class DeleteProductCommandHandler:
    """
    Business Logic Summary

    Context & Purpose: Полное удаление товара из системы.
    Validations: Строгая проверка прав (владелец или админ).
    Side Effects: Товар удаляется из базы данных.
    """

    def __init__(self, uow: CatalogUnitOfWork, identity: IdentityGateway) -> None:
        self._uow = uow
        self._authorizer = ProductAuthorizer(identity)

    async def execute(self, command: DeleteProductCommand) -> Result[None]:
        async with self._uow:
            product = await self._authorizer.load_for_mutation(
                self._uow.products, command.actor, command.product_id
            )
            deleted = await self._uow.products.delete(product.id)
            if deleted is None:
                raise ProductNotFoundError
            await self._uow.commit()
        logger.info(
            "Товар удалён: product_id=%s actor=%s",
            command.product_id,
            command.actor.user_id,
        )
        return Result[None].ok(None)
