from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, call
from uuid import uuid4

import pytest

from core.application.errors import ProductImageNotFoundError
from core.application.ports import Actor, IdentityGateway, ProductImageStorage
from core.application.product_image_lifecycle import ProductImageLifecycle
from core.domain.entities.product import Product
from core.domain.product_image import ProductImage
from core.domain.repositories import ProductRepository
from core.domain.unit_of_work import CatalogUnitOfWork
from core.domain.value_objects.product_id import ProductId


@dataclass
class Scenario:
    service: ProductImageLifecycle
    actor: Actor
    id: ProductId
    products: AsyncMock
    uow: AsyncMock
    storage: AsyncMock

    @property
    def key(self) -> str:
        return f"products/{self.id.value}/image"

    def existing(self, *, key: str | None = None) -> ProductImage:
        now = datetime.now(UTC)
        return ProductImage(self.id, key or self.key, "image/jpeg", 3, now, now)

    async def upload(self) -> bool:
        return await self.service.replace(
            self.id.value, self.actor, b"new!", "image/png"
        )

    async def delete(self) -> None:
        await self.service.delete(self.id.value, self.actor)


@pytest.fixture
def case() -> Scenario:
    id_ = ProductId.create(uuid4())
    actor = Actor(uuid4(), "owner-token")
    products = AsyncMock(spec=ProductRepository)
    products.get_by_id.return_value = Product(
        id_,
        name="Товар",
        description="",
        price=10,
        category="Общее",
        user_id=actor.user_id,
        is_active=True,
    )
    products.lock_for_image_mutation.return_value = True
    products.get_product_image.return_value = None
    uow = AsyncMock(spec=CatalogUnitOfWork)
    uow.products = products
    storage = AsyncMock(spec=ProductImageStorage)
    return Scenario(
        ProductImageLifecycle(uow, AsyncMock(spec=IdentityGateway), storage, "bucket"),
        actor,
        id_,
        products,
        uow,
        storage,
    )


async def test_first_upload_uses_stable_key_and_audited_metadata(
    case: Scenario,
) -> None:
    assert not await case.upload()
    case.storage.read_object.assert_not_called()
    case.storage.put_object.assert_awaited_once_with(
        "bucket", case.key, b"new!", "image/png"
    )
    case.products.upsert_product_image.assert_awaited_once_with(
        case.id,
        s3_key=case.key,
        content_type="image/png",
        size_bytes=4,
        actor_user_id=case.actor.user_id,
    )
    case.uow.commit.assert_awaited_once()


async def test_replaces_stable_object_without_deleting_it(case: Scenario) -> None:
    case.products.get_product_image.return_value = case.existing()
    case.storage.read_object.return_value = b"old"

    assert await case.upload()
    case.storage.read_object.assert_awaited_once()
    case.storage.put_object.assert_awaited_once_with(
        "bucket", case.key, b"new!", "image/png"
    )
    case.storage.delete_object.assert_not_called()


@pytest.mark.parametrize("replace_image", [False, True])
async def test_delete_or_replace_keeps_shared_seed_object(
    case: Scenario, replace_image: bool
) -> None:
    case.products.get_product_image.return_value = case.existing(key="seed/sample.jpg")
    if replace_image:
        assert await case.upload()
    else:
        await case.delete()
    case.storage.delete_object.assert_not_called()
    case.storage.read_object.assert_not_called()


async def test_sql_write_failure_leaves_storage_untouched(case: Scenario) -> None:
    case.products.upsert_product_image.side_effect = RuntimeError("metadata failure")

    with pytest.raises(RuntimeError, match="metadata failure"):
        await case.upload()

    case.storage.put_object.assert_not_called()
    case.storage.delete_object.assert_not_called()
    case.uow.commit.assert_not_called()


async def test_upload_failure_restores_existing_bytes_before_rollback(
    case: Scenario,
) -> None:
    case.products.get_product_image.return_value = case.existing()
    case.storage.read_object.return_value = b"old"
    case.storage.put_object.side_effect = [OSError("upload failed"), None]

    with pytest.raises(OSError, match="upload failed"):
        await case.upload()

    assert case.storage.put_object.await_args_list == [
        call("bucket", case.key, b"new!", "image/png"),
        call("bucket", case.key, b"old", "image/jpeg"),
    ]
    case.uow.commit.assert_not_called()


async def test_commit_failure_cleans_up_first_upload(case: Scenario) -> None:
    case.uow.commit.side_effect = RuntimeError("commit failed")

    with pytest.raises(RuntimeError, match="commit failed"):
        await case.upload()

    case.storage.delete_object.assert_awaited_once_with("bucket", case.key)


@pytest.mark.parametrize("committed", [False, True])
async def test_ambiguous_replacement_commit_consults_current_metadata(
    case: Scenario, committed: bool
) -> None:
    old = case.existing()
    new = replace(
        old,
        content_type="image/png",
        size_bytes=4,
        updated_at=old.updated_at + timedelta(seconds=1),
    )
    case.products.get_product_image.side_effect = [old, new if committed else old]
    case.storage.read_object.return_value = b"old"
    case.uow.commit.side_effect = RuntimeError("commit response lost")

    with pytest.raises(RuntimeError, match="commit response lost"):
        await case.upload()

    expected = [call("bucket", case.key, b"new!", "image/png")]
    if not committed:
        expected.append(call("bucket", case.key, b"old", "image/jpeg"))
    assert case.storage.put_object.await_args_list == expected


@pytest.mark.parametrize("replaced_concurrently", [False, True])
async def test_deletes_object_after_metadata_commit_if_key_is_still_unused(
    case: Scenario, replaced_concurrently: bool
) -> None:
    old = case.existing()
    case.products.get_product_image.side_effect = [
        old,
        old if replaced_concurrently else None,
    ]

    async def verify_commit_first(*_args: object) -> None:
        case.uow.commit.assert_awaited_once()

    case.storage.delete_object.side_effect = verify_commit_first
    await case.delete()
    case.products.delete_product_image.assert_awaited_once_with(
        case.id, actor_user_id=case.actor.user_id
    )
    assert case.storage.delete_object.await_count == (0 if replaced_concurrently else 1)


async def test_delete_storage_failure_leaves_only_an_unreferenced_object(
    case: Scenario,
) -> None:
    case.products.get_product_image.side_effect = [case.existing(), None]
    case.storage.delete_object.side_effect = OSError("cleanup failed")

    await case.delete()

    case.uow.commit.assert_awaited_once()
    case.storage.delete_object.assert_awaited_once_with("bucket", case.key)


async def test_delete_of_missing_image_does_not_touch_storage(case: Scenario) -> None:
    with pytest.raises(ProductImageNotFoundError):
        await case.delete()

    case.storage.delete_object.assert_not_called()
    case.uow.commit.assert_not_called()
