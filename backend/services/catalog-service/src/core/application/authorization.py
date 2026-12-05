# ruff: noqa: E501
from uuid import UUID

from kernel_platform.security import ActorRole

from core.application.errors import ProductAccessDeniedError, ProductNotFoundError
from core.application.ports import Actor, IdentityGateway, IdentityUser
from core.domain.entities.product import Product
from core.domain.repositories import ProductRepository
from core.domain.value_objects.product_id import ProductId


class ProductAuthorizer:
    """Правила авторизации приложения, общие для use case'ов товара."""

    def __init__(self, identity: IdentityGateway) -> None:
        self._identity = identity

    async def is_admin(self, actor: Actor) -> bool:
        info = await self._identity.fetch_current_user(actor.token)
        return info.role == ActorRole.ADMIN and info.is_active

    async def fetch_current_user(self, actor: Actor) -> IdentityUser:
        return await self._identity.fetch_current_user(actor.token)

    async def require_owner_or_admin(self, actor: Actor, product: Product) -> None:
        if actor.user_id == product.user_id:
            return
        if await self.is_admin(actor):
            return
        raise ProductAccessDeniedError

    async def load_for_mutation(
        self, products: ProductRepository, actor: Actor, product_id: UUID
    ) -> Product:
        product = await products.get_by_id(ProductId.create(product_id))
        if product is None:
            raise ProductNotFoundError
        await self.require_owner_or_admin(actor, product)
        return product
