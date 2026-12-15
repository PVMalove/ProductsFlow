import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal

from kernel_domain.result import Result
from kernel_platform.event_sourcing import EventStreamId
from observability_core.trace_context import serialize_trace_context
from persistence_postgres.event_store import PostgresEventStore
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy import Select, delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.application.catalog_list_cursor import encode_catalog_cursor
from core.application.ports import (
    ProductAuditAction,
    ProductCommandPort,
    ProductQueryPort,
)
from core.application.queries.batch_checkout_quotes import CheckoutQuoteSnapshot
from core.application.tenant_scope import get_catalog_tenant
from core.domain.entities.product import Product
from core.domain.events.product_domain_event import ProductImported
from core.domain.product_image import ProductImage
from core.domain.repositories import (
    CatalogListCursor,
    PageInfo,
    ProductListSortOption,
    ProductPage,
)
from core.domain.repositories import (
    ProductRepository as ProductRepositoryPort,
)
from core.domain.value_objects.product_id import ProductId
from infrastructure.db.audit import ProductAuditLog
from infrastructure.db.entity_configurations.models import (
    ProductImageModel,
    ProductModel,
)
from infrastructure.db.owner_read_model import OwnerReadModelRow
from infrastructure.db.product_event_codec import (
    AGGREGATE_TYPE,
    encode_product_event,
    restore_product,
)

# Алиас, а не `list[ProductModel]` напрямую в аннотациях адаптера:
# метод `list` (AC issue #148) одноимённый с builtin'ом внутри той же
# области видимости класса — mypy резолвит голый `list[...]` в аннотациях
# методов этого класса в сам метод, а не в builtin (известная особенность
# self-referencing имён в теле класса).
_ProductRows = list[ProductModel]


def _to_domain(row: ProductModel) -> Product:
    return Product.reconstitute(
        ProductId.create(row.id),
        name=row.name,
        description=row.description,
        price=row.price,
        category=row.category,
        user_id=row.user_id,
        is_active=row.is_active,
        search_revision=row.search_revision,
        created_at=row.created_at,
    )


def _to_image_domain(row: ProductImageModel) -> ProductImage:
    return ProductImage(
        product_id=ProductId.create(row.product_id),
        s3_key=row.s3_key,
        content_type=row.content_type,
        size_bytes=row.size_bytes,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _catalog_cursor(
    row: ProductModel, *, sort: ProductListSortOption
) -> CatalogListCursor:
    sort_value: datetime | Decimal = (
        row.created_at if sort is ProductListSortOption.NEWEST else row.price
    )
    return CatalogListCursor(
        sort=sort,
        sort_value=sort_value,
        product_id=row.id,
    )


class ProductRepository:
    """CRUD + keyset-пагинация для `Product` (issue #148).

    Мутирующие методы добавляют ORM-изменения и дренируют доменные события в
    outbox в точке мутации. Фиксация транзакции принадлежит CatalogUnitOfWork
    (ADR 0006), поэтому этот адаптер никогда не коммитит самостоятельно.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        name: str,
        description: str,
        price: Decimal | float,
        category: str,
        user_id: uuid.UUID,
    ) -> Result[Product]:
        result = Product.create(
            ProductId.new_id(),
            name=name,
            description=description,
            price=price,
            category=category,
            user_id=user_id,
        )
        if result.is_err:
            return result

        product = result.value
        persisted = await self._persist_events(product, 0)
        if persisted.is_err:
            return Result[Product].fail(persisted.error)
        self.session.add(
            ProductModel(
                id=product.id.value,
                tenant_id=get_catalog_tenant(),
                name=product.name,
                description=product.description,
                price=product.price,
                category=product.category,
                user_id=product.user_id,
                is_active=product.is_active,
                search_revision=product.search_revision,
                created_at=product.created_at,
            )
        )
        return result

    async def get_checkout_snapshots(
        self, product_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, CheckoutQuoteSnapshot]:
        rows = await self.session.execute(
            select(ProductModel, OwnerReadModelRow.is_active)
            .outerjoin(
                OwnerReadModelRow, OwnerReadModelRow.user_id == ProductModel.user_id
            )
            .where(ProductModel.id.in_(product_ids))
        )
        return {
            product.id: CheckoutQuoteSnapshot(_to_domain(product), active is True)
            for product, active in rows
        }

    async def get_by_id(self, product_id: ProductId) -> Product | None:
        row = await self.session.scalar(
            select(ProductModel).where(ProductModel.id == product_id.value)
        )
        return _to_domain(row) if row is not None else None

    async def update(
        self,
        product_id: ProductId,
        *,
        name: str | None = None,
        description: str | None = None,
        price: Decimal | float | None = None,
        category: str | None = None,
    ) -> Result[Product] | None:
        loaded = await self._load_for_update(product_id)
        if loaded is None:
            return None
        row, product, version = loaded

        result = product.update(
            name=name, description=description, price=price, category=category
        )
        if result.is_err:
            return Result[Product].fail(result.error)

        persisted = await self._persist_events(product, version)
        if persisted.is_err:
            return Result[Product].fail(persisted.error)

        row.name = product.name
        row.description = product.description
        row.price = product.price
        row.category = product.category
        row.search_revision = product.search_revision
        return Result[Product].ok(product)

    async def activate(self, product_id: ProductId) -> Result[Product] | None:
        return await self._toggle_active(product_id, activate=True)

    async def deactivate(self, product_id: ProductId) -> Result[Product] | None:
        return await self._toggle_active(product_id, activate=False)

    async def delete(self, product_id: ProductId) -> Product | None:
        loaded = await self._load_for_update(product_id)
        if loaded is None:
            return None
        row, product, version = loaded

        product.mark_deleted()
        persisted = await self._persist_events(product, version)
        if persisted.is_err:
            # The command port returns only found/not found. A locked stream
            # can fail to append only when persistent data is inconsistent.
            raise RuntimeError(persisted.error.code)
        await self.session.delete(row)
        return product

    async def lock_for_image_mutation(self, product_id: ProductId) -> bool:
        locked_id = await self.session.scalar(
            select(ProductModel.id)
            .where(ProductModel.id == product_id.value)
            .with_for_update()
        )
        return locked_id is not None

    async def get_product_image(self, product_id: ProductId) -> ProductImage | None:
        row = await self.session.scalar(
            select(ProductImageModel).where(
                ProductImageModel.product_id == product_id.value
            )
        )
        return _to_image_domain(row) if row is not None else None

    async def get_product_images_by_ids(
        self, product_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, ProductImage]:
        if not product_ids:
            return {}
        rows = await self.session.scalars(
            select(ProductImageModel).where(
                ProductImageModel.product_id.in_(product_ids)
            )
        )
        return {row.product_id: _to_image_domain(row) for row in rows}

    async def upsert_product_image(
        self,
        product_id: ProductId,
        *,
        s3_key: str,
        content_type: str,
        size_bytes: int,
        actor_user_id: uuid.UUID,
    ) -> ProductImage:
        insert_stmt = pg_insert(ProductImageModel).values(
            product_id=product_id.value,
            tenant_id=get_catalog_tenant(),
            s3_key=s3_key,
            content_type=content_type,
            size_bytes=size_bytes,
        )
        upsert_stmt = insert_stmt.on_conflict_do_update(
            index_elements=[ProductImageModel.product_id],
            set_={
                "s3_key": insert_stmt.excluded.s3_key,
                "content_type": insert_stmt.excluded.content_type,
                "size_bytes": insert_stmt.excluded.size_bytes,
                "updated_at": func.now(),
            },
        ).returning(ProductImageModel)
        row = (await self.session.execute(upsert_stmt)).scalar_one()
        image = _to_image_domain(row)
        self.session.add(
            ProductAuditLog(
                action=ProductAuditAction.IMAGE_UPDATED,
                product_id=product_id.value,
                tenant_id=get_catalog_tenant(),
                actor_user_id=str(actor_user_id),
                description=(
                    f"Загружена картинка товара (content_type={content_type}, "
                    f"size_bytes={size_bytes})"
                ),
            )
        )
        return image

    async def delete_product_image(
        self, product_id: ProductId, *, actor_user_id: uuid.UUID
    ) -> None:
        await self.session.execute(
            delete(ProductImageModel).where(
                ProductImageModel.product_id == product_id.value
            )
        )
        self.session.add(
            ProductAuditLog(
                action=ProductAuditAction.IMAGE_DELETED,
                product_id=product_id.value,
                tenant_id=get_catalog_tenant(),
                actor_user_id=str(actor_user_id),
                description="Удалена картинка товара",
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
        # Списки не персонализированы и не имеют admin-обхода (ADR 0008)
        # — деактивированный Товар и Товар деактивированного (или ещё не
        # добранного, issue #149) Владельца одинаково скрыты из выдачи для
        # всех, включая самого Владельца. INNER JOIN: Товар, чей Владелец ещё
        # не появился в owner_read_model (ни событием, ни синхронным
        # добором), из списков тоже не виден — тот же осторожный дефолт, что
        # и на прямом обращении по id.
        base_stmt = (
            select(ProductModel)
            .join(OwnerReadModelRow, OwnerReadModelRow.user_id == ProductModel.user_id)
            .where(
                ProductModel.is_active.is_(True), OwnerReadModelRow.is_active.is_(True)
            )
        )
        if category is not None:
            base_stmt = base_stmt.where(ProductModel.category == category)
        if min_price is not None:
            base_stmt = base_stmt.where(ProductModel.price >= min_price)
        if max_price is not None:
            base_stmt = base_stmt.where(ProductModel.price <= max_price)

        sort_col = (
            ProductModel.created_at
            if sort == ProductListSortOption.NEWEST
            else ProductModel.price
        )
        sort_desc = sort in (
            ProductListSortOption.NEWEST,
            ProductListSortOption.PRICE_DESC,
        )

        if before is not None:
            if sort_desc:
                stmt = base_stmt.where(
                    tuple_(sort_col, ProductModel.id)
                    > (before.sort_value, before.product_id)
                ).order_by(sort_col.asc(), ProductModel.id.asc())
            else:
                stmt = base_stmt.where(
                    tuple_(sort_col, ProductModel.id)
                    < (before.sort_value, before.product_id)
                ).order_by(sort_col.desc(), ProductModel.id.desc())

            page, has_prev = await self._overfetch(stmt, limit)
            page.reverse()
            has_more = True
        else:
            stmt = base_stmt
            if after is not None:
                if sort_desc:
                    stmt = stmt.where(
                        tuple_(sort_col, ProductModel.id)
                        < (after.sort_value, after.product_id)
                    )
                else:
                    stmt = stmt.where(
                        tuple_(sort_col, ProductModel.id)
                        > (after.sort_value, after.product_id)
                    )

            if sort_desc:
                stmt = stmt.order_by(sort_col.desc(), ProductModel.id.desc())
            else:
                stmt = stmt.order_by(sort_col.asc(), ProductModel.id.asc())

            page, has_more = await self._overfetch(stmt, limit)
            has_prev = after is not None

        if not page:
            return ProductPage(
                items=[],
                page_info=PageInfo(
                    next_cursor=None, prev_cursor=None, has_more=False, has_prev=False
                ),
            )

        return ProductPage(
            items=[_to_domain(row) for row in page],
            page_info=PageInfo(
                next_cursor=(
                    encode_catalog_cursor(_catalog_cursor(page[-1], sort=sort))
                    if has_more
                    else None
                ),
                prev_cursor=(
                    encode_catalog_cursor(_catalog_cursor(page[0], sort=sort))
                    if has_prev
                    else None
                ),
                has_more=has_more,
                has_prev=has_prev,
            ),
        )

    async def _toggle_active(
        self, product_id: ProductId, *, activate: bool
    ) -> Result[Product] | None:
        loaded = await self._load_for_update(product_id)
        if loaded is None:
            return None
        row, product, version = loaded

        result = product.activate() if activate else product.deactivate()
        if result.is_err:
            return Result[Product].fail(result.error)

        persisted = await self._persist_events(product, version)
        if persisted.is_err:
            return Result[Product].fail(persisted.error)

        row.is_active = product.is_active
        row.search_revision = product.search_revision
        return Result[Product].ok(product)

    async def _load_for_update(
        self, product_id: ProductId
    ) -> tuple[ProductModel, Product, int] | None:
        row = await self.session.scalar(
            select(ProductModel)
            .where(ProductModel.id == product_id.value)
            .with_for_update()
        )
        if row is None:
            return None
        store = PostgresEventStore(await self.session.connection())
        stream_id = EventStreamId(AGGREGATE_TYPE, product_id.value)
        stream = await store.read(stream_id, for_update=True)
        if stream is not None:
            product = restore_product(stream)
            if product.is_deleted or product.search_revision != row.search_revision:
                raise RuntimeError("Product projection and event stream diverged")
            return row, product, stream.version

        # Import products provisioned through legacy clients or fixtures.
        baseline = ProductImported(
            product_id=product_id,
            user_id=row.user_id,
            name=row.name,
            description=row.description,
            category=row.category,
            price=Decimal(str(row.price)),
            is_active=row.is_active,
            search_revision=row.search_revision,
            created_at=row.created_at,
            occurred_on_utc=row.created_at.replace(tzinfo=UTC),
        )
        imported = await store.append(stream_id, 0, (encode_product_event(baseline),))
        if imported.is_err:
            raise RuntimeError(imported.error.code)
        return row, Product.from_history((baseline,)), imported.value

    async def _persist_events(self, product: Product, version: int) -> Result[int]:
        events = product.pull_events()
        trace_context = serialize_trace_context()
        store = PostgresEventStore(await self.session.connection())
        result = await store.append(
            EventStreamId(AGGREGATE_TYPE, product.id.value),
            version,
            tuple(
                encode_product_event(event, trace_context=trace_context)
                for event in events
            ),
        )
        if result.is_ok:
            tenant_id = get_catalog_tenant()
            tenant_fields = {} if tenant_id is None else {"tenant_id": str(tenant_id)}
            self.session.add_all(
                OutboxMessage(
                    aggregate_type=event.aggregate_type,
                    aggregate_id=event.aggregate_id(),
                    event_type=event.event_type,
                    payload={**event.to_payload(), **tenant_fields},
                    occurred_at=event.occurred_on_utc,
                    trace_context=trace_context,
                )
                for event in events
            )
        return result

    async def _overfetch(
        self, stmt: Select[tuple[ProductModel]], limit: int
    ) -> tuple[_ProductRows, bool]:
        rows: _ProductRows = list(
            (await self.session.scalars(stmt.limit(limit + 1))).all()
        )
        return rows[:limit], len(rows) > limit


# Статическая структурная проверка: mypy убеждается, что конкретная
# реализация удовлетворяет каждую операцию, требуемую доменным контрактом
# репозитория.
_product_repository_implementation: type[ProductRepositoryPort] = ProductRepository
_product_command_port_implementation: type[ProductCommandPort] = ProductRepository
_product_query_port_implementation: type[ProductQueryPort] = ProductRepository
