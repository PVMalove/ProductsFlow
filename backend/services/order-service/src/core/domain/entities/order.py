# ruff: noqa: E501
"""Domain-агрегат Order (issue #372, ADR 0016). PK — самостоятельный
синтетический `uuid.UUID` (не производный от `cart_id`/`user_id`, D4:
пользователь может оформить несколько заказов).

`OrderStatus` — внешний, прескрайбленный ADR 0016:7 набор, не раскрывающий
внутренний Saga Step; `OrderSagaStep` — внутреннее состояние, отдельное поле
(D4). Saga достигает `PENDING`/`FAILED` (#372/#375) и `COMPLETED` после
подтверждённого capture (#376); `CANCELLED` (отмена владельцем) и `EXPIRED`
(истечение резерва) — #377: оба допустимы только для `PENDING` до запроса
capture и компенсируются теми же шагами `COMPENSATING`/`COMPENSATED`.

Конструктор вызывается только через `create()` (новый заказ) или
`reconstitute()` (гидратация из БД)."""

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, StrEnum

from kernel_domain.entity import Entity

from core.domain.events.order_domain_event import OrderCompleted, SoldOrderItem
from core.domain.order_failure_reason import OrderFailureReason


class OrderStatus(Enum):
    PENDING = "pending"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    FAILED = "failed"


class OrderSagaStep(Enum):
    AWAITING_RESERVATION = "awaiting_reservation"
    RESERVATION_FAILED = "reservation_failed"
    RESERVATION_TIMED_OUT = "reservation_timed_out"
    RELEASING_LATE_RESERVATION = "releasing_late_reservation"
    # issue #375, D1: заменяет `reservation_confirmed` (#372) — после резерва
    # Saga ждёт результата `payment.authorize.v1`.
    AWAITING_AUTHORIZATION = "awaiting_authorization"
    AWAITING_ALLOCATION = "awaiting_allocation"
    # issue #376, D1: резерв переведён в allocation — Saga ждёт результата
    # `payment.capture.v1`.
    AWAITING_CAPTURE = "awaiting_capture"
    PENDING_RECONCILIATION = "pending_reconciliation"
    # Терминал успешной Saga: capture подтверждён, Order `COMPLETED`. Имя
    # шага нарочно отличается от значения `OrderStatus` (CONTEXT.md).
    CAPTURED = "captured"
    # Терминальный внешний статус уже выставлен (`FAILED` после отказа/
    # таймаута авторизации, `CANCELLED` после отмены), резерв ещё
    # освобождается.
    COMPENSATING = "compensating"
    # Резерв освобождён, строки возвращены в Cart; Order остаётся в истории
    # со своим терминальным статусом (`FAILED`/`CANCELLED`/`EXPIRED`).
    COMPENSATED = "compensated"

    @property
    def awaits_reply(self) -> bool:
        """Определяет, ждёт ли шаг подтверждения от участника саги."""
        return self in (
            OrderSagaStep.AWAITING_RESERVATION,
            OrderSagaStep.AWAITING_AUTHORIZATION,
            OrderSagaStep.AWAITING_ALLOCATION,
            OrderSagaStep.AWAITING_CAPTURE,
            OrderSagaStep.PENDING_RECONCILIATION,
            OrderSagaStep.COMPENSATING,
            OrderSagaStep.RELEASING_LATE_RESERVATION,
        )


class AuthorizationOutcome(Enum):
    """issue #375, D1: результат `payment.authorize.v1` — по одному на каждый
    факт payment-service (`payment.authorized.v1`,
    `payment.authorization_declined.v1`, `payment.authorization_timed_out.v1`)."""

    AUTHORIZED = "authorized"
    DECLINED = "declined"
    TIMED_OUT = "timed_out"


class ReleaseReason(StrEnum):
    """issue #377, D7: `reason` факта `inventory.released.v1` — резерв
    освобождён по команде Saga (`MANUAL`) либо истёк по TTL (`EXPIRED`)."""

    MANUAL = "manual"
    EXPIRED = "expired"


class ReservationReleaseOutcome(Enum):
    """issue #377: что сделал `Order.apply_reservation_release` — вызывающий
    выбирает по исходу побочные эффекты (void, Cart)."""

    # Нет перехода (повтор, терминал, `AWAITING_CAPTURE`, `manual` вне
    # `COMPENSATING`).
    IGNORED = "ignored"
    LATE_RESERVATION_RELEASED = "late_reservation_released"
    # `COMPENSATING` -> `COMPENSATED`: строки Order уже забраны из Cart,
    # возвращаются в него.
    COMPENSATION_COMPLETED = "compensation_completed"
    # Истечение после результата резерва: строки Order забраны из Cart —
    # вызывающий аннулирует сохранённую авторизацию и возвращает строки.
    EXPIRED_LINES_TAKEN = "expired_lines_taken"
    # Истечение в `AWAITING_RESERVATION`: строки ещё в Cart под блокировкой
    # этого Order — вызывающий только разблокирует их.
    EXPIRED_LINES_LOCKED = "expired_lines_locked"


FAILURE_REASON_PAYMENT_DECLINED = OrderFailureReason.PAYMENT_DECLINED.wire_name
FAILURE_REASON_PAYMENT_TIMED_OUT = OrderFailureReason.PAYMENT_TIMED_OUT.wire_name
# issue #377, D1: `failure_reason` несёт и причину отмены/истечения — она же
# попадает в `unavailable_reason` возвращённых строк Cart.
FAILURE_REASON_CANCELLED_BY_CUSTOMER = (
    OrderFailureReason.CANCELLED_BY_CUSTOMER.wire_name
)
FAILURE_REASON_RESERVATION_EXPIRED = OrderFailureReason.RESERVATION_EXPIRED.wire_name
FAILURE_REASON_SAGA_TIMED_OUT = "SAGA_TIMED_OUT"
FAILURE_REASON_CAPTURE_NOT_COMPLETED = "CAPTURE_NOT_COMPLETED"

# issue #377, D1/R1: «до capture» — до запроса `payment.capture.v1`. В
# `AWAITING_CAPTURE` capture уже отправлен: void после него — тихий no-op
# payment-service, void до него отправляет capture в DLQ.
STEPS_BEFORE_CAPTURE = frozenset(
    {
        OrderSagaStep.AWAITING_RESERVATION,
        OrderSagaStep.AWAITING_AUTHORIZATION,
        OrderSagaStep.AWAITING_ALLOCATION,
    }
)


@dataclass(frozen=True)
class OrderLine:
    """Дочерняя сущность агрегата `Order` — plain `uuid.UUID` id, тот же
    прецедент, что `CartLine`/`ReservationLine`. `unit_price_kopecks` —
    коммерческий снимок из авторитетного Catalog quote, не пересчитывается
    позже (ADR 0016:5,9,17)."""

    id: uuid.UUID
    product_id: uuid.UUID
    quantity: int
    unit_price_kopecks: int


class Order(Entity[uuid.UUID]):
    def __init__(
        self,
        id: uuid.UUID,
        *,
        user_id: uuid.UUID | None,
        status: OrderStatus,
        saga_step: OrderSagaStep,
        lines: list[OrderLine],
        failure_reason: str | None,
        created_at: datetime,
        payment_authorization_id: uuid.UUID | None,
        payment_method_token: str | None = None,
        anonymized_at: datetime | None = None,
    ) -> None:
        super().__init__(id)
        if any(line.quantity <= 0 or line.unit_price_kopecks < 0 for line in lines):
            raise ValueError(
                "order line requires a positive quantity and non-negative price"
            )
        if (user_id is None) != (anonymized_at is not None):
            raise ValueError(
                "order requires either a customer or its anonymization date"
            )
        self.user_id = user_id
        self.anonymized_at = anonymized_at
        self._status = status
        self._saga_step = saga_step
        self._lines = tuple(lines)
        self._failure_reason = failure_reason
        self.created_at = created_at
        self._payment_authorization_id = payment_authorization_id
        self.payment_method_token = payment_method_token

    @property
    def status(self) -> OrderStatus:
        return self._status

    @property
    def saga_step(self) -> OrderSagaStep:
        return self._saga_step

    @property
    def failure_reason(self) -> str | None:
        return self._failure_reason

    @property
    def payment_authorization_id(self) -> uuid.UUID | None:
        return self._payment_authorization_id

    @property
    def lines(self) -> tuple[OrderLine, ...]:
        return self._lines

    @classmethod
    def create(
        cls,
        id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        lines: list[OrderLine],
        created_at: datetime,
        payment_method_token: str | None = None,
    ) -> "Order":
        return cls(
            id,
            user_id=user_id,
            status=OrderStatus.PENDING,
            saga_step=OrderSagaStep.AWAITING_RESERVATION,
            lines=lines,
            failure_reason=None,
            created_at=created_at,
            payment_authorization_id=None,
            payment_method_token=payment_method_token,
        )

    @classmethod
    def reconstitute(
        cls,
        id: uuid.UUID,
        *,
        user_id: uuid.UUID | None,
        status: OrderStatus,
        saga_step: OrderSagaStep,
        lines: list[OrderLine],
        failure_reason: str | None,
        created_at: datetime,
        payment_authorization_id: uuid.UUID | None = None,
        payment_method_token: str | None = None,
        anonymized_at: datetime | None = None,
    ) -> "Order":
        return cls(
            id,
            user_id=user_id,
            status=status,
            saga_step=saga_step,
            lines=lines,
            failure_reason=failure_reason,
            created_at=created_at,
            payment_authorization_id=payment_authorization_id,
            payment_method_token=payment_method_token,
            anonymized_at=anonymized_at,
        )

    def authorization_amount_kopecks(self) -> int:
        """issue #375, D1/DoD 1: сумма к авторизации — только строки,
        подтверждённые резервом. После `apply_reservation_result` `lines` уже
        усечены до подтверждённых, поэтому исходный полный итог Cart сюда не
        попадает."""
        return sum(line.quantity * line.unit_price_kopecks for line in self._lines)

    def apply_reservation_result(
        self, *, confirmed_product_ids: frozenset[uuid.UUID]
    ) -> bool:
        """Применяет факт `inventory.reserved.v1` (issue #372, D7). Возвращает
        `False` без мутации, если Saga уже покинула `AWAITING_RESERVATION` —
        двухслойная идемпотентность (issue #367's прецедент): вызывающий
        (event-consumer) уже прошёл `processed_messages`-гейт по `message_id`,
        этот guard дополнительно ловит повторную доставку с ДРУГИМ
        `message_id`, несущую тот же бизнес-факт.

        issue #377, D1: Order, отменённый, пока резерв был в пути, сохраняет
        статус и причину; результат резерва решает только компенсацию.
        Отменённый с подтверждёнными строками — `COMPENSATING` (строки усечены
        до подтверждённых, резерв надо освободить); иначе — `COMPENSATED`
        (резерва нет). Истёкший Order сюда не попадает: `expire` сразу
        `COMPENSATED`, поздний результат отсекает проверка шага.
        После таймаута поздний непустой резерв переходит к освобождению.
        Строки корзины к этому моменту уже разблокированы."""
        if self._saga_step is OrderSagaStep.RESERVATION_TIMED_OUT:
            if confirmed_product_ids:
                self._saga_step = OrderSagaStep.RELEASING_LATE_RESERVATION
            else:
                self._saga_step = OrderSagaStep.COMPENSATED
            return True

        if self._saga_step is not OrderSagaStep.AWAITING_RESERVATION:
            return False

        if self._status is not OrderStatus.PENDING:
            if self._status is OrderStatus.CANCELLED and confirmed_product_ids:
                self._keep_confirmed_lines(confirmed_product_ids)
                self._saga_step = OrderSagaStep.COMPENSATING
            else:
                self._saga_step = OrderSagaStep.COMPENSATED
            return True

        if not confirmed_product_ids:
            self._status = OrderStatus.FAILED
            self._saga_step = OrderSagaStep.RESERVATION_FAILED
            self._failure_reason = OrderFailureReason.NO_ITEMS_AVAILABLE.wire_name
            return True

        self._keep_confirmed_lines(confirmed_product_ids)
        self._saga_step = OrderSagaStep.AWAITING_AUTHORIZATION
        return True

    def _keep_confirmed_lines(self, product_ids: frozenset[uuid.UUID]) -> None:
        self._lines = tuple(
            line for line in self._lines if line.product_id in product_ids
        )

    def apply_authorization_result(
        self, *, outcome: AuthorizationOutcome, authorization_id: uuid.UUID
    ) -> bool:
        """Применяет результат `payment.authorize.v1` (issue #375, D1).
        Возвращает `False` без мутации вне `AWAITING_AUTHORIZATION` — та же
        двухслойная идемпотентность, что `apply_reservation_result`.

        Успех сохраняет `authorization_id` и переводит Saga к allocation
        (статус остаётся `PENDING`). Отказ/таймаут — компенсируемый
        терминальный результат: внешний статус сразу `FAILED`, Saga переходит
        в `COMPENSATING` (резерв освобождается отдельным шагом)."""
        if self._saga_step is not OrderSagaStep.AWAITING_AUTHORIZATION:
            return False

        if outcome is AuthorizationOutcome.AUTHORIZED:
            self._payment_authorization_id = authorization_id
            self._saga_step = OrderSagaStep.AWAITING_ALLOCATION
            return True

        self._status = OrderStatus.FAILED
        self._failure_reason = (
            FAILURE_REASON_PAYMENT_DECLINED
            if outcome is AuthorizationOutcome.DECLINED
            else FAILURE_REASON_PAYMENT_TIMED_OUT
        )
        self._saga_step = OrderSagaStep.COMPENSATING
        return True

    def apply_allocation_result(self) -> bool:
        """Применяет факт `inventory.allocated.v1` (issue #376, D1): Saga
        переходит к capture, статус остаётся `PENDING`. Возвращает `False`
        без мутации вне `AWAITING_ALLOCATION` — та же двухслойная
        идемпотентность: повтор с другим `message_id` и результат не в своём
        шаге не продвигают Saga."""
        if self._saga_step is not OrderSagaStep.AWAITING_ALLOCATION:
            return False
        self._saga_step = OrderSagaStep.AWAITING_CAPTURE
        return True

    def start_capture_reconciliation(self) -> bool:
        """Переводит неизвестное списание в шаг сверки, сохраняя внешний статус."""
        if self._saga_step is not OrderSagaStep.AWAITING_CAPTURE:
            return False
        self._saga_step = OrderSagaStep.PENDING_RECONCILIATION
        return True

    def confirm_capture_absence(self, *, authorization_id: uuid.UUID) -> bool:
        """Начинает компенсацию после справочного подтверждения отсутствия списания."""
        if (
            self._saga_step is not OrderSagaStep.PENDING_RECONCILIATION
            or self._payment_authorization_id != authorization_id
        ):
            return False
        self._status = OrderStatus.FAILED
        self._failure_reason = FAILURE_REASON_CAPTURE_NOT_COMPLETED
        self._saga_step = OrderSagaStep.COMPENSATING
        return True

    def apply_capture_result(
        self,
        *,
        authorization_id: uuid.UUID,
        causation_id: uuid.UUID,
        occurred_at: datetime,
    ) -> bool:
        """Применяет факт `payment.captured.v1` (issue #376, D1): Order
        `COMPLETED`, Saga в терминальном `CAPTURED`, одно событие
        `OrderCompleted` для transactional outbox. Возвращает `False` без
        мутации и без события вне ожидания списания или сверки (повторная доставка,
        capture раньше allocation, любой результат после `CAPTURED`) и для
        capture чужой авторизации (`authorization_id` не совпадает с
        сохранённым `payment_authorization_id`)."""
        if self._saga_step not in (
            OrderSagaStep.AWAITING_CAPTURE,
            OrderSagaStep.PENDING_RECONCILIATION,
        ):
            return False
        if authorization_id != self._payment_authorization_id:
            return False
        self._status = OrderStatus.COMPLETED
        self._saga_step = OrderSagaStep.CAPTURED
        self.add_domain_event(
            OrderCompleted(
                order_id=self.id,
                causation_id=causation_id,
                occurred_on_utc=occurred_at,
                items=tuple(
                    SoldOrderItem(line.product_id, line.quantity)
                    for line in self._lines
                ),
            )
        )
        return True

    def complete_compensation(self) -> bool:
        """Фиксирует освобождение резерва (`inventory.released.v1`, issue
        #375, D1). `False` без мутации вне `COMPENSATING` (повторная доставка
        или release в другом шаге). `lines` не усекаются: Order остаётся в
        истории со своими строками и терминальным статусом (`FAILED` или
        `CANCELLED`, issue #377)."""
        if self._saga_step is not OrderSagaStep.COMPENSATING:
            return False
        self._saga_step = OrderSagaStep.COMPENSATED
        return True

    def cancel(self) -> bool:
        """Отмена владельцем (issue #377, D1). `False` без мутации, если
        Order не `PENDING` или Saga уже запросила capture. Иначе Order
        `CANCELLED` с причиной `CANCELLED_BY_CUSTOMER` и Saga в
        `COMPENSATING` (вызывающий освобождает резерв и аннулирует сохранённую
        авторизацию). В `AWAITING_RESERVATION` шаг сохраняется: результат
        резерва в пути, компенсацию решает `apply_reservation_result`."""
        if not self._terminate_before_capture(
            OrderStatus.CANCELLED, FAILURE_REASON_CANCELLED_BY_CUSTOMER
        ):
            return False
        if self._saga_step is not OrderSagaStep.AWAITING_RESERVATION:
            self._saga_step = OrderSagaStep.COMPENSATING
        return True

    def anonymize(self, *, at: datetime) -> bool:
        """Удаляет связь с покупателем и возвращает признак отмены до capture."""
        if self.user_id is None:
            return False
        cancelled = self.cancel()
        self.user_id = None
        self.anonymized_at = at
        self.payment_method_token = None
        return cancelled

    def time_out_before_capture(self) -> bool:
        """Завершает ожидание до списания и сохраняет путь для поздних ответов."""
        awaiting_reservation = self._saga_step is OrderSagaStep.AWAITING_RESERVATION
        cancelled_in_flight = (
            self._status is OrderStatus.CANCELLED and awaiting_reservation
        )
        if not cancelled_in_flight and not self._terminate_before_capture(
            OrderStatus.FAILED, FAILURE_REASON_SAGA_TIMED_OUT
        ):
            return False
        self._saga_step = (
            OrderSagaStep.RESERVATION_TIMED_OUT
            if awaiting_reservation
            else OrderSagaStep.COMPENSATING
        )
        return True

    def expire(self) -> bool:
        """Истечение резерва (`inventory.released.v1` с `reason=expired`,
        issue #377, D1). Тот же guard, что `cancel`: `False` без мутации, если
        Order не `PENDING` или Saga уже запросила capture (allocated резерв
        не истекает). Иначе Order `EXPIRED` с причиной `RESERVATION_EXPIRED`
        и Saga сразу `COMPENSATED` — inventory уже освободил резерв, а
        поздний `inventory.reserved.v1` отсекается guard'ом
        `apply_reservation_result`."""
        if not self._terminate_before_capture(
            OrderStatus.EXPIRED, FAILURE_REASON_RESERVATION_EXPIRED
        ):
            return False
        self._saga_step = OrderSagaStep.COMPENSATED
        return True

    def apply_reservation_release(
        self, *, reason: ReleaseReason
    ) -> ReservationReleaseOutcome:
        """Применяет факт `inventory.released.v1` (issue #375 D1, #377 D4/D7)
        и возвращает исход. В `COMPENSATING` любой `reason` завершает
        компенсацию: резерв освобождён в обоих случаях. Иначе только
        `reason=expired` что-то меняет: `PENDING` до запроса capture истекает
        (`expire`), а отменённый, пока результат резерва был в пути
        (`CANCELLED` + `AWAITING_RESERVATION`), сразу `COMPENSATED` — статус и
        причина отмены сохраняются. Остальное — `IGNORED` без мутации."""
        if self._saga_step is OrderSagaStep.RELEASING_LATE_RESERVATION or (
            self._saga_step is OrderSagaStep.RESERVATION_TIMED_OUT
            and reason is ReleaseReason.EXPIRED
        ):
            self._saga_step = OrderSagaStep.COMPENSATED
            return ReservationReleaseOutcome.LATE_RESERVATION_RELEASED
        if self.complete_compensation():
            return ReservationReleaseOutcome.COMPENSATION_COMPLETED
        if reason is not ReleaseReason.EXPIRED:
            return ReservationReleaseOutcome.IGNORED

        in_flight = self._saga_step is OrderSagaStep.AWAITING_RESERVATION
        if self._status is OrderStatus.CANCELLED and in_flight:
            self._saga_step = OrderSagaStep.COMPENSATED
            return ReservationReleaseOutcome.EXPIRED_LINES_LOCKED
        if not self.expire():
            return ReservationReleaseOutcome.IGNORED
        if in_flight:
            return ReservationReleaseOutcome.EXPIRED_LINES_LOCKED
        return ReservationReleaseOutcome.EXPIRED_LINES_TAKEN

    def record_late_authorization(self, *, authorization_id: uuid.UUID) -> bool:
        """Фиксирует успешную авторизацию после отмены, истечения резерва или
        таймаута саги. Вызывающий обязан её аннулировать
        (`payment.void.v1`). `False` без мутации для любого другого статуса и
        для уже сохранённой авторизации (повторный факт не ставит второй
        void)."""
        timed_out = (
            self._status is OrderStatus.FAILED
            and self._failure_reason == FAILURE_REASON_SAGA_TIMED_OUT
        )
        if (
            self._status not in (OrderStatus.CANCELLED, OrderStatus.EXPIRED)
            and not timed_out
        ):
            return False
        if self._payment_authorization_id is not None:
            return False
        self._payment_authorization_id = authorization_id
        return True

    def _terminate_before_capture(self, status: OrderStatus, reason: str) -> bool:
        """Общий скелет `cancel`/`expire` (issue #377): guard «`PENDING` до
        запроса capture», затем терминальный статус и причина. Шаг Saga
        выставляет вызывающий."""
        if not self._is_pending_before_capture():
            return False
        self._status = status
        self._failure_reason = reason
        return True

    def _is_pending_before_capture(self) -> bool:
        return (
            self._status is OrderStatus.PENDING
            and self._saga_step in STEPS_BEFORE_CAPTURE
        )
