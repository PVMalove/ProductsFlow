import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from kernel_domain import PRIVATE_MARKER
from kernel_domain.entity import Entity
from kernel_domain.result import Result

from core.domain.entities.cart_line import CartLine
from core.domain.entities.order import OrderLine
from core.domain.errors import CartErrors
from core.domain.value_objects.cart_id import CartId

_MISSING = object()
_MAX_QUANTITY = 2**31 - 1

# issue #372, D7: единственная причина, по которой строка остаётся в Cart
# после частичного резерва, — `InventoryReserved.unavailable_lines` не несёт
# текстовый reason, только (product_id, requested_quantity).
UNAVAILABLE_REASON_INSUFFICIENT_STOCK = "insufficient_stock"


class Cart(Entity[CartId]):
    """Агрегат серверной корзины (issue #369). Один `Cart` на пользователя
    (`UNIQUE(user_id)`, обеспечивается на уровне БД/репозитория, D3). Владеет
    своими `CartLine` — все мутации строк идут только через методы этого
    агрегата. Никаких доменных событий сегодня (архитектурный бриф D1) —
    RabbitMQ/outbox-обвязка вне скоупа #369."""

    def __init__(
        self,
        id: CartId,
        *,
        user_id: uuid.UUID,
        lines: list[CartLine] | None = None,
        created_at: datetime | None = None,
        version: uuid.UUID | None = None,
    ) -> None:
        super().__init__(PRIVATE_MARKER, id=id)
        self.user_id = user_id
        self.lines = list(lines) if lines is not None else []
        if any(not 0 < line.quantity <= _MAX_QUANTITY for line in self.lines):
            raise ValueError("cart line quantity is outside the supported range")
        if len({line.product_id for line in self.lines}) != len(self.lines):
            raise ValueError("a cart may contain only one line per product")
        self.created_at = created_at or datetime.now(UTC)
        self.version = version or uuid.uuid4()

    @classmethod
    def create(cls, id: CartId, *, user_id: uuid.UUID) -> "Cart":
        # Без Result — создание пустой корзины не может провалиться по
        # бизнес-правилу (архитектурный бриф D3/domain design).
        return cls(id, user_id=user_id)

    @classmethod
    def reconstitute(
        cls,
        id: CartId,
        *,
        user_id: uuid.UUID,
        lines: list[CartLine],
        created_at: datetime,
        version: uuid.UUID,
    ) -> "Cart":
        return cls(
            id,
            user_id=user_id,
            lines=lines,
            created_at=created_at,
            version=version,
        )

    def add_line(
        self, *, line_id: uuid.UUID, product_id: uuid.UUID, quantity: int, now: datetime
    ) -> Result[CartLine]:
        if not 0 < quantity <= _MAX_QUANTITY:
            return Result[CartLine].fail(CartErrors.invalid_quantity())

        existing = self._line_by_product_id(product_id)
        if existing is not None:
            # issue #372, D3: строка, вошедшая в Checkout Selection, не
            # может мутироваться до терминального результата Saga.
            if existing.locked_by_order_id is not None:
                return Result[CartLine].fail(CartErrors.line_locked())
            # D4: повторное добавление того же товара увеличивает quantity
            # уже существующей строки, а не создаёт отдельную запись.
            if existing.quantity > _MAX_QUANTITY - quantity:
                return Result[CartLine].fail(CartErrors.invalid_quantity())
            existing.quantity += quantity
            self.version = uuid.uuid4()
            return Result[CartLine].ok(existing)

        line = CartLine(
            id=line_id, product_id=product_id, quantity=quantity, added_at=now
        )
        self.lines.append(line)
        self.version = uuid.uuid4()
        return Result[CartLine].ok(line)

    def update_line_quantity(
        self, *, line_id: uuid.UUID, quantity: int
    ) -> Result[CartLine]:
        if not 0 < quantity <= _MAX_QUANTITY:
            return Result[CartLine].fail(CartErrors.invalid_quantity())

        line = self._line_by_id(line_id)
        if line is None:
            return Result[CartLine].fail(CartErrors.line_not_found())
        if line.locked_by_order_id is not None:
            return Result[CartLine].fail(CartErrors.line_locked())

        if line.quantity != quantity:
            line.quantity = quantity
            self.version = uuid.uuid4()
        return Result[CartLine].ok(line)

    def remove_line(self, *, line_id: uuid.UUID) -> Result[None]:
        line = self._line_by_id(line_id)
        if line is None:
            return Result[None].fail(CartErrors.line_not_found())
        if line.locked_by_order_id is not None:
            return Result[None].fail(CartErrors.line_locked())

        self.lines.remove(line)
        self.version = uuid.uuid4()
        return Result[None].ok(None)

    def lock_for_checkout(self, *, order_id: uuid.UUID) -> None:
        """issue #372, D3/D5: фиксирует Checkout Selection — блокирует все
        текущие строки корзины на выбранный заказ, атомарно в одной
        транзакции с созданием `Order` (вызывающий отвечает за commit)."""
        changed = False
        for line in self.lines:
            if line.locked_by_order_id != order_id:
                line.locked_by_order_id = order_id
                changed = True
        if changed:
            self.version = uuid.uuid4()

    def has_locked_lines(self) -> bool:
        """issue #372 (code-review fix): true, если хотя бы одна строка уже
        заблокирована активным (нетерминальным) Checkout Selection'ом —
        терминальное разрешение Saga всегда снимает блокировку (`unlock_all`/
        `resolve_partial_reservation`), поэтому непустой
        `locked_by_order_id` однозначно означает ещё не завершённый заказ.
        `CheckoutCommandHandler` использует это, чтобы отклонить второй,
        последовательный checkout той же корзины вместо того, чтобы
        `lock_for_checkout` молча переназначил блокировку на новый заказ."""
        return any(line.locked_by_order_id is not None for line in self.lines)

    def unlock_all(self, *, order_id: uuid.UUID) -> None:
        """issue #372, D7 п.1: нулевой результат резерва — просто снимает
        блокировку, не трогая состав корзины/`unavailable_reason` (AC4)."""
        changed = False
        for line in self.lines:
            if line.locked_by_order_id == order_id:
                line.locked_by_order_id = None
                changed = True
        if changed:
            self.version = uuid.uuid4()

    def resolve_partial_reservation(
        self, *, order_id: uuid.UUID, confirmed_product_ids: frozenset[uuid.UUID]
    ) -> None:
        """issue #372, D7 п.2: подтверждённые строки становятся Order lines
        и физически удаляются из корзины; недоступные — разблокируются и
        помечаются причиной (AC5)."""
        remaining: list[CartLine] = []
        changed = False
        for line in self.lines:
            if line.locked_by_order_id != order_id:
                remaining.append(line)
                continue
            changed = True
            if line.product_id in confirmed_product_ids:
                continue
            line.locked_by_order_id = None
            line.unavailable_reason = UNAVAILABLE_REASON_INSUFFICIENT_STOCK
            remaining.append(line)
        self.lines = remaining
        if changed:
            self.version = uuid.uuid4()

    def return_order_lines(
        self, *, lines: Sequence[OrderLine], reason: str, now: datetime
    ) -> None:
        """issue #375, D2: компенсация — строки Order возвращаются в корзину
        с причиной результата (ADR 0016:19). Для каждой строки:

        - товара нет в корзине — новая свободная строка с `id` строки Order
          (повторная вставка упадёт на PK, а не задублирует строку);
        - свободная строка того же товара (покупатель добавил его снова) —
          `quantity` складывается, причина проставляется (merge D4 #369);
        - строка того же товара заблокирована другим активным Checkout
          Selection — остаётся без изменений (freeze ADR 0016:11), количество
          не добавляется (R7 брифа #375)."""
        changed = False
        for order_line in lines:
            existing = self._line_by_product_id(order_line.product_id)
            if existing is None:
                changed = True
                self.lines.append(
                    CartLine(
                        id=order_line.id,
                        product_id=order_line.product_id,
                        quantity=order_line.quantity,
                        added_at=now,
                        unavailable_reason=reason,
                    )
                )
                continue
            if existing.locked_by_order_id is not None:
                continue
            existing.quantity += order_line.quantity
            existing.unavailable_reason = reason
            changed = True
        if changed:
            self.version = uuid.uuid4()

    def _line_by_id(self, line_id: uuid.UUID) -> CartLine | None:
        for line in self.lines:
            if line.id == line_id:
                return line
        return None

    def _line_by_product_id(self, product_id: uuid.UUID) -> CartLine | None:
        for line in self.lines:
            if line.product_id == product_id:
                return line
        return None
