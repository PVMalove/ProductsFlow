from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from core.application.authorization import ProductAuthorizer
from core.application.errors import (
    IdentityUnavailableError,
    ProductAccessDeniedError,
    ProductNotFoundError,
)
from core.application.ports import Actor, IdentityGateway, IdentityUser
from core.domain.entities.product import Product
from core.domain.repositories import ProductRepository
from core.domain.value_objects.product_id import ProductId


@pytest.mark.parametrize(
    ("role", "active", "allowed"),
    [("admin", True, True), ("user", True, False), ("admin", False, False)],
)
async def test_non_owner_requires_current_active_admin(
    role: str, active: bool, allowed: bool
) -> None:
    product = Product(
        ProductId.new_id(),
        name="Товар",
        description="",
        price=1,
        category="Категория",
        user_id=uuid4(),
        is_active=True,
    )
    actor = Actor(uuid4(), "token")
    products = AsyncMock(spec=ProductRepository)
    products.get_by_id.return_value = product
    identity = AsyncMock(spec=IdentityGateway)
    identity.fetch_current_user.return_value = IdentityUser(actor.user_id, role, active)
    authorizer = ProductAuthorizer(identity)

    if allowed:
        assert (
            await authorizer.load_for_mutation(products, actor, product.id.value)
            is product
        )
    else:
        with pytest.raises(ProductAccessDeniedError):
            await authorizer.load_for_mutation(products, actor, product.id.value)
    identity.fetch_current_user.assert_awaited_once_with("token")


async def test_owner_and_missing_product_do_not_call_identity() -> None:
    actor = Actor(uuid4(), "token")
    product = Product(
        ProductId.new_id(),
        name="Товар",
        description="",
        price=1,
        category="Категория",
        user_id=actor.user_id,
        is_active=True,
    )
    products = AsyncMock(spec=ProductRepository)
    products.get_by_id.side_effect = [product, None]
    identity = AsyncMock(spec=IdentityGateway)
    authorizer = ProductAuthorizer(identity)

    assert (
        await authorizer.load_for_mutation(products, actor, product.id.value) is product
    )
    with pytest.raises(ProductNotFoundError):
        await authorizer.load_for_mutation(products, actor, uuid4())
    identity.fetch_current_user.assert_not_awaited()


async def test_non_owner_fails_closed_when_identity_is_unavailable() -> None:
    product = Product(
        ProductId.new_id(),
        name="Товар",
        description="",
        price=1,
        category="Категория",
        user_id=uuid4(),
        is_active=True,
    )
    products = AsyncMock(spec=ProductRepository)
    products.get_by_id.return_value = product
    identity = AsyncMock(spec=IdentityGateway)
    identity.fetch_current_user.side_effect = IdentityUnavailableError

    with pytest.raises(IdentityUnavailableError):
        await ProductAuthorizer(identity).load_for_mutation(
            products, Actor(uuid4(), "token"), product.id.value
        )
