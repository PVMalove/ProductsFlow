import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import TypedDict

from kernel_domain.entity import Entity
from kernel_domain.errors import Error, ErrorList
from kernel_domain.result import Result

from core.domain.errors import CatalogErrors
from core.domain.events.product_domain_event import (
    ProductActivated,
    ProductCreated,
    ProductDeactivated,
    ProductDeleted,
    ProductEvent,
    ProductImported,
    ProductSnapshotEvent,
    ProductUpdated,
)
from core.domain.value_objects.product_id import ProductId

NAME_MIN_LENGTH = 3
NAME_MAX_LENGTH = 100
CATEGORY_MIN_LENGTH = 3
CATEGORY_MAX_LENGTH = 100


class _SnapshotEventFields(TypedDict):
    product_id: ProductId
    user_id: uuid.UUID
    name: str
    description: str
    category: str
    price: Decimal
    is_active: bool
    search_revision: int
    created_at: datetime


def _validate(*, name: str, category: str, price: Decimal) -> Error | None:
    errors: list[Error] = []
    if not (NAME_MIN_LENGTH <= len(name) <= NAME_MAX_LENGTH):
        errors.append(CatalogErrors.invalid_name(NAME_MIN_LENGTH, NAME_MAX_LENGTH))
    if not (CATEGORY_MIN_LENGTH <= len(category) <= CATEGORY_MAX_LENGTH):
        errors.append(
            CatalogErrors.invalid_category(CATEGORY_MIN_LENGTH, CATEGORY_MAX_LENGTH)
        )
    if not price.is_finite() or price < 0:
        errors.append(CatalogErrors.invalid_price())
    if not errors:
        return None
    return ErrorList.of(errors)


class Product(Entity[ProductId]):
    """Агрегат Товара (issue #148, ADR 0011). `user_id` — идентификатор
    Владельца из identity-service (`UserId`, GUID); больше не FK в БД catalog
    (Владелец резолвится через `OwnerReadModel`, TD §4.2)."""

    def __init__(
        self,
        id: ProductId,
        *,
        name: str,
        description: str,
        price: Decimal | float,
        category: str,
        user_id: uuid.UUID,
        is_active: bool,
        search_revision: int = 1,
        created_at: datetime | None = None,
    ) -> None:
        super().__init__(id)
        exact_price = Decimal(str(price))
        if not exact_price.is_finite() or exact_price < 0:
            raise ValueError("product price must be non-negative")
        self.name = name
        self.description = description
        self.price = exact_price
        self.category = category
        self.user_id = user_id
        self.is_active = is_active
        self.is_deleted = False
        self.search_revision = search_revision
        self.created_at = (
            created_at
            if created_at is not None
            else datetime.now(UTC).replace(tzinfo=None)
        )

    @classmethod
    def create(
        cls,
        id: ProductId,
        *,
        name: str,
        description: str,
        price: Decimal | float,
        category: str,
        user_id: uuid.UUID,
    ) -> Result["Product"]:
        exact_price = Decimal(str(price))
        error = _validate(name=name, category=category, price=exact_price)
        if error is not None:
            return Result[Product].fail(error)

        product = cls(
            id,
            name=name,
            description=description,
            price=exact_price,
            category=category,
            user_id=user_id,
            is_active=True,
        )
        product.add_domain_event(
            ProductCreated(
                **product._snapshot_event_fields(),
            )
        )
        return Result[Product].ok(product)

    @classmethod
    def reconstitute(
        cls,
        id: ProductId,
        *,
        name: str,
        description: str,
        price: Decimal | float,
        category: str,
        user_id: uuid.UUID,
        is_active: bool,
        search_revision: int = 1,
        created_at: datetime,
    ) -> "Product":
        return cls(
            id,
            name=name,
            description=description,
            price=price,
            category=category,
            user_id=user_id,
            is_active=is_active,
            search_revision=search_revision,
            created_at=created_at,
        )

    @classmethod
    def from_history(cls, history: Sequence[ProductEvent]) -> "Product":
        if not history or not isinstance(history[0], (ProductCreated, ProductImported)):
            raise ValueError("Product history must begin with creation or import")
        initial = history[0]
        if isinstance(initial, ProductCreated) and (
            initial.search_revision != 1 or not initial.is_active
        ):
            raise ValueError("A new product must be active at revision 1")

        versioned_ids: set[uuid.UUID] = set()
        snapshot: ProductSnapshotEvent = initial
        for index, event in enumerate(history, start=1):
            if (
                not event.id.int
                or event.id in versioned_ids
                or not event.product_id.value.int
                or event.occurred_on_utc.year == 1
            ):
                raise ValueError("Invalid or duplicate Product event identity")
            versioned_ids.add(event.id)
            if isinstance(event, ProductSnapshotEvent):
                cls._validate_snapshot(event)
            if index == 1:
                continue
            if not isinstance(
                event,
                (ProductUpdated, ProductActivated, ProductDeactivated, ProductDeleted),
            ):
                raise ValueError("Unsupported Product event in history")
            if (
                event.product_id != snapshot.product_id
                or event.user_id != snapshot.user_id
                or event.search_revision != snapshot.search_revision + 1
                or event.search_revision > 2**31 - 1
            ):
                raise ValueError("Product event identity or revision is inconsistent")
            if isinstance(event, ProductDeleted):
                if index != len(history):
                    raise ValueError("A deleted product cannot have later events")
                continue
            cls._validate_transition(snapshot, event)
            snapshot = event

        product = cls.reconstitute(
            snapshot.product_id,
            name=snapshot.name,
            description=snapshot.description,
            price=snapshot.price,
            category=snapshot.category,
            user_id=snapshot.user_id,
            is_active=snapshot.is_active,
            search_revision=snapshot.search_revision,
            created_at=snapshot.created_at,
        )
        last = history[-1]
        if isinstance(last, ProductDeleted):
            product.is_deleted = True
            product.is_active = False
            product.search_revision = last.search_revision
        return product

    @staticmethod
    def _validate_snapshot(snapshot: ProductSnapshotEvent) -> None:
        if (
            not snapshot.user_id.int
            or not 1 <= snapshot.search_revision <= 2**31 - 1
            or snapshot.created_at.year == 1
            or _validate(
                name=snapshot.name, category=snapshot.category, price=snapshot.price
            )
        ):
            raise ValueError("Product snapshot violates domain invariants")

    @staticmethod
    def _validate_transition(
        previous: ProductSnapshotEvent, event: ProductSnapshotEvent
    ) -> None:
        if previous.created_at != event.created_at:
            raise ValueError("Product creation timestamp cannot change")
        if isinstance(event, ProductUpdated):
            if previous.is_active != event.is_active:
                raise ValueError("A product update cannot change activity")
            return
        if (
            previous.is_active == event.is_active
            or event.is_active != isinstance(event, ProductActivated)
            or (previous.name, previous.category, previous.description, previous.price)
            != (event.name, event.category, event.description, event.price)
        ):
            raise ValueError("Product activity event has an invalid transition")

    def update(
        self,
        *,
        name: str | None = None,
        description: str | None = None,
        price: Decimal | float | None = None,
        category: str | None = None,
    ) -> Result[None]:
        """Частичное обновление (см. CONTEXT.md «Обновление товара»): `None`
        значит «поле не прислано» — то же самое `exclude_unset`, что применяет
        репозиторий монолита, только на уровне домена, а не `setattr`."""
        exact_price = Decimal(str(price)) if price is not None else self.price
        error = _validate(
            name=name if name is not None else self.name,
            category=category if category is not None else self.category,
            price=exact_price,
        )
        if error is not None:
            return Result[None].fail(error)

        if name is not None:
            self.name = name
        if description is not None:
            self.description = description
        self.price = exact_price
        if category is not None:
            self.category = category

        self._advance_search_revision()
        self.add_domain_event(ProductUpdated(**self._snapshot_event_fields()))
        return Result[None].ok(None)

    def activate(self) -> Result[None]:
        if self.is_active:
            return Result[None].fail(CatalogErrors.already_active())

        self.is_active = True
        self._advance_search_revision()
        self.add_domain_event(ProductActivated(**self._snapshot_event_fields()))
        return Result[None].ok(None)

    def deactivate(self) -> Result[None]:
        if not self.is_active:
            return Result[None].fail(CatalogErrors.already_deactivated())

        self.is_active = False
        self._advance_search_revision()
        self.add_domain_event(ProductDeactivated(**self._snapshot_event_fields()))
        return Result[None].ok(None)

    def mark_deleted(self) -> Result[None]:
        """Удаление — не переход состояния агрегата (строка просто исчезает
        из БД, CONTEXT.md «Удаление»), но само событие всё равно должно уйти
        в Outbox — репозиторий вызывает это перед `session.delete()`."""
        self._advance_search_revision()
        self.is_deleted = True
        self.is_active = False
        self.add_domain_event(
            ProductDeleted(
                product_id=self.id,
                user_id=self.user_id,
                search_revision=self.search_revision,
            )
        )
        return Result[None].ok(None)

    def _advance_search_revision(self) -> None:
        self.search_revision += 1

    def _snapshot_event_fields(self) -> _SnapshotEventFields:
        return {
            "product_id": self.id,
            "user_id": self.user_id,
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "price": self.price,
            "is_active": self.is_active,
            "search_revision": self.search_revision,
            "created_at": self.created_at,
        }
