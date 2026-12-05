# ruff: noqa: E501
"""Команда и handler deactivate-product."""

import logging
import uuid
from dataclasses import dataclass

from kernel_domain.result import Result

from contracts.product import ProductView
from core.application.authorization import ProductAuthorizer
from core.application.errors import ProductNotFoundError
from core.application.ports import (
    Actor,
    IdentityGateway,
)
from core.application.views import product_view
from core.domain.unit_of_work import CatalogUnitOfWork

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DeactivateProductCommand:
    """DTO для команды деактивации товара."""

    product_id: uuid.UUID
    actor: Actor


class DeactivateProductCommandHandler:
    """
    Business Logic Summary

    Context & Purpose: Деактивация товара, скрытие его из общего каталога.
    Validations: Проверка прав (владелец или админ).
    Side Effects: Статус товара в репозитории меняется на неактивный.
    """

    def __init__(self, uow: CatalogUnitOfWork, identity: IdentityGateway) -> None:
        self._uow = uow
        self._authorizer = ProductAuthorizer(identity)

    async def execute(self, command: DeactivateProductCommand) -> Result[ProductView]:
        async with self._uow:
            product = await self._authorizer.load_for_mutation(
                self._uow.products, command.actor, command.product_id
            )
            result = await self._uow.products.deactivate(product.id)
            if result is None:
                raise ProductNotFoundError
            if result.is_err:
                logger.warning(
                    "Деактивация товара отклонена: product_id=%s code=%s",
                    command.product_id,
                    result.error.code,
                )
                return Result[ProductView].fail(result.error)
            await self._uow.commit()
        logger.info(
            "Товар деактивирован: product_id=%s actor=%s",
            command.product_id,
            command.actor.user_id,
        )
        return Result[ProductView].ok(product_view(result.value))
