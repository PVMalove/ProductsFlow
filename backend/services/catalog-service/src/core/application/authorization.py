# ruff: noqa: E501
from kernel_platform.security import ActorRole

from core.application.errors import ProductAccessDeniedError
from core.application.ports import Actor, IdentityGateway, IdentityUser
from core.domain.entities.product import Product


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
