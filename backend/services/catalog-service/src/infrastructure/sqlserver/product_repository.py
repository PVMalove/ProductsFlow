"""SQL Server adapter for Catalog application and domain repository ports."""

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from kernel_domain.result import Result
from observability.context import actor_id_var
from sqlalchemy import (
    and_,
    delete,
    insert,
    or_,
    select,
    update,
)
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from core.application.catalog_list_cursor import encode_catalog_cursor
from core.application.ports import ProductAuditAction
from core.application.tenant_scope import get_catalog_tenant
from core.domain.entities.product import Product
from core.domain.product_image import ProductImage
from core.domain.repositories import (
    CatalogListCursor,
    PageInfo,
    ProductListSortOption,
    ProductPage,
)
from core.domain.value_objects.product_id import ProductId
from infrastructure.sqlserver.products import (
    SqlServerProductStore,
    product_snapshot,
    tenant_scope,
)
from infrastructure.sqlserver.schema import audit, images, owners, products


def _image(row: RowMapping) -> ProductImage:
    return ProductImage(
        product_id=ProductId.create(row["product_id"]),
        s3_key=row["s3_key"],
        content_type=row["content_type"],
        size_bytes=row["size_bytes"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class SqlServerProductRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _store(self) -> SqlServerProductStore:
        actor = actor_id_var.get()
        try:
            actor_id = UUID(str(actor)) if actor is not None else None
        except ValueError:
            actor_id = None
        return SqlServerProductStore(
            await self._session.connection(), get_catalog_tenant(), actor_id
        )

    async def create(
        self,
        *,
        name: str,
        description: str,
        price: Decimal | float,
        category: str,
        user_id: UUID,
    ) -> Result[Product]:
        created = Product.create(
            ProductId.new_id(),
            name=name,
            description=description,
            price=price,
            category=category,
            user_id=user_id,
        )
        if created.is_err:
            return created
        version = await (await self._store()).add(created.value)
        return Result[Product].fail(version.error) if version.is_err else created

    async def get_by_id(self, product_id: ProductId) -> Product | None:
        row = (
            (
                await self._session.execute(
                    select(products).where(
                        products.c.id == product_id.value,
                        tenant_scope(products.c.tenant_id, get_catalog_tenant()),
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        return product_snapshot(row) if row is not None else None

    async def _change(
        self,
        product_id: ProductId,
        mutate: Callable[[Product], Result[None]],
    ) -> Result[Product] | None:
        store = await self._store()
        locked = await store.lock(product_id)
        if locked is None:
            return None
        product, version = locked
        proposed = mutate(product)
        if proposed.is_err:
            return Result[Product].fail(proposed.error)
        saved = await store.save_locked(product, version)
        if saved.is_err:
            return Result[Product].fail(saved.error)
        return Result[Product].ok(product)

    async def update(
        self,
        product_id: ProductId,
        *,
        name: str | None = None,
        description: str | None = None,
        price: Decimal | float | None = None,
        category: str | None = None,
    ) -> Result[Product] | None:
        return await self._change(
            product_id,
            lambda product: product.update(
                name=name, description=description, price=price, category=category
            ),
        )

    async def activate(self, product_id: ProductId) -> Result[Product] | None:
        return await self._change(product_id, Product.activate)

    async def deactivate(self, product_id: ProductId) -> Result[Product] | None:
        return await self._change(product_id, Product.deactivate)

    async def delete(self, product_id: ProductId) -> Product | None:
        store = await self._store()
        locked = await store.lock(product_id)
        if locked is None:
            return None
        product, version = locked
        product.mark_deleted()
        saved = await store.save_locked(product, version)
        if saved.is_err:
            raise RuntimeError(saved.error.code)
        return product

    async def lock_for_image_mutation(self, product_id: ProductId) -> bool:
        statement = (
            select(products.c.id)
            .where(
                products.c.id == product_id.value,
                tenant_scope(products.c.tenant_id, get_catalog_tenant()),
            )
            .with_hint(products, "WITH (UPDLOCK, ROWLOCK)", "mssql")
        )
        return await self._session.scalar(statement) is not None

    async def get_product_image(self, product_id: ProductId) -> ProductImage | None:
        return (await self.get_product_images_by_ids([product_id.value])).get(
            product_id.value
        )

    async def get_product_images_by_ids(
        self, product_ids: Sequence[UUID]
    ) -> dict[UUID, ProductImage]:
        rows = (
            await self._session.execute(
                select(images).where(
                    images.c.product_id.in_(product_ids),
                    tenant_scope(images.c.tenant_id, get_catalog_tenant()),
                )
            )
        ).mappings()
        return {row["product_id"]: _image(row) for row in rows}

    async def upsert_product_image(
        self,
        product_id: ProductId,
        *,
        s3_key: str,
        content_type: str,
        size_bytes: int,
        actor_user_id: UUID,
    ) -> ProductImage:
        now = datetime.now(UTC)
        previous = await self.get_product_image(product_id)
        changes = {
            "s3_key": s3_key,
            "content_type": content_type,
            "size_bytes": size_bytes,
            "updated_at": now,
        }
        if previous is None:
            await self._session.execute(
                insert(images).values(
                    product_id=product_id.value,
                    tenant_id=get_catalog_tenant(),
                    created_at=now,
                    **changes,
                )
            )
        else:
            await self._session.execute(
                update(images)
                .where(
                    images.c.product_id == product_id.value,
                    tenant_scope(images.c.tenant_id, get_catalog_tenant()),
                )
                .values(**changes)
            )
        await self._audit_image(
            product_id, actor_user_id, ProductAuditAction.IMAGE_UPDATED, now
        )
        return ProductImage(
            product_id,
            s3_key,
            content_type,
            size_bytes,
            previous.created_at if previous else now,
            now,
        )

    async def delete_product_image(
        self, product_id: ProductId, *, actor_user_id: UUID
    ) -> None:
        await self._session.execute(
            delete(images).where(
                images.c.product_id == product_id.value,
                tenant_scope(images.c.tenant_id, get_catalog_tenant()),
            )
        )
        await self._audit_image(
            product_id,
            actor_user_id,
            ProductAuditAction.IMAGE_DELETED,
            datetime.now(UTC),
        )

    async def _audit_image(
        self,
        product_id: ProductId,
        actor: UUID,
        action: ProductAuditAction,
        now: datetime,
    ) -> None:
        description = (
            "Загружена картинка товара"
            if action is ProductAuditAction.IMAGE_UPDATED
            else "Удалена картинка товара"
        )
        await self._session.execute(
            insert(audit).values(
                tenant_id=get_catalog_tenant(),
                product_id=product_id.value,
                actor_user_id=str(actor),
                action=action.value,
                description=description,
                created_at=now,
            )
        )

    async def list(
        self,
        *,
        limit: int,
        after: CatalogListCursor | None = None,
        before: CatalogListCursor | None = None,
        category: str | None = None,
        min_price: Decimal | float | None = None,
        max_price: Decimal | float | None = None,
        sort: ProductListSortOption = ProductListSortOption.NEWEST,
    ) -> ProductPage:
        statement = (
            select(products)
            .join(owners, owners.c.user_id == products.c.user_id)
            .where(
                tenant_scope(products.c.tenant_id, get_catalog_tenant()),
                products.c.is_active == True,  # noqa: E712
                owners.c.is_active == True,  # noqa: E712
            )
        )
        if category is not None:
            statement = statement.where(products.c.category == category)
        if min_price is not None:
            statement = statement.where(products.c.price >= min_price)
        if max_price is not None:
            statement = statement.where(products.c.price <= max_price)
        key = (
            products.c.created_at
            if sort is ProductListSortOption.NEWEST
            else products.c.price
        )
        backwards = before is not None
        descending = (sort is not ProductListSortOption.PRICE_ASC) != backwards
        cursor = before or after
        if cursor is not None:
            value = cursor.sort_value
            if isinstance(value, datetime):
                value = value.replace(tzinfo=UTC)
            order = key < value if descending else key > value
            tie = (
                products.c.id < cursor.product_id
                if descending
                else products.c.id > cursor.product_id
            )
            statement = statement.where(or_(order, and_(key == value, tie)))
        order_columns = (
            (key.desc(), products.c.id.desc())
            if descending
            else (key.asc(), products.c.id.asc())
        )
        rows = (
            (
                await self._session.execute(
                    statement.order_by(*order_columns).limit(limit + 1)
                )
            )
            .mappings()
            .all()
        )
        page = [product_snapshot(row) for row in rows[:limit]]
        if backwards:
            page.reverse()

        def cursor_for(product: Product) -> str:
            value = (
                product.created_at
                if sort is ProductListSortOption.NEWEST
                else product.price
            )
            return encode_catalog_cursor(
                CatalogListCursor(sort, value, product.id.value)
            )

        has_more = bool(page) and (backwards or len(rows) > limit)
        has_prev = bool(page) and (
            len(rows) > limit if backwards else after is not None
        )
        return ProductPage(
            page,
            PageInfo(
                next_cursor=cursor_for(page[-1]) if has_more else None,
                prev_cursor=cursor_for(page[0]) if has_prev else None,
                has_more=has_more,
                has_prev=has_prev,
            ),
        )
