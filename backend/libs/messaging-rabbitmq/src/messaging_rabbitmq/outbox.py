# ruff: noqa: E501
import json
import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Protocol

import aio_pika.exceptions
from aio_pika import DeliveryMode, Message
from aio_pika.abc import AbstractExchange
from aiormq.exceptions import DeliveryError
from kernel_platform.outbox.records import OutboxRecord
from kernel_platform.outbox.settings import (
    DEFAULT_BATCH_SIZE,
    DEFAULT_PUBLISH_TIMEOUT_SECONDS,
)
from kernel_platform.outbox.settings import (
    compute_backoff as compute_backoff,
)
from observability_core.trace_context import (
    deserialize_trace_context,
    extract_trace_context,
    inject_trace_context,
)
from opentelemetry import trace
from opentelemetry.trace import SpanKind
from pamqp.commands import Basic
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

logger = logging.getLogger(__name__)


type OutboxRow = OutboxMessage | OutboxRecord


class MessageBuilder(Protocol):
    def __call__(self, row: OutboxRow, *, headers: dict[str, Any]) -> Message: ...


def build_message(row: OutboxRow, *, headers: dict[str, Any] | None = None) -> Message:
    """Пакует ORM-модель Outbox-сообщения в сырое AMQP сообщение `aio-pika`.

    Форсирует `message_id` из базы для дедупликации, выставляет `DeliveryMode.PERSISTENT` для надежности.

    Args:
        row (OutboxMessage): Запись из таблички аутбокса.

    Returns:
        Message: Сформированное сообщение для брокера."""
    message_headers: dict[str, Any] = (
        headers if headers is not None else deserialize_trace_context(row.trace_context)
    )
    return Message(
        body=json.dumps(row.payload).encode(),
        message_id=str(row.id),
        content_type="application/json",
        delivery_mode=DeliveryMode.PERSISTENT,
        timestamp=row.occurred_at,
        type=row.event_type,
        headers=message_headers,
    )


async def publish_message(
    exchange: AbstractExchange,
    row: OutboxRow,
    *,
    timeout_seconds: float,
    message_builder: MessageBuilder = build_message,
) -> object:
    """Publish one Outbox row under a child span of its stored trace context."""
    tracer = trace.get_tracer(__name__)
    with tracer.start_as_current_span(
        "publish_message",
        context=extract_trace_context(row.trace_context),
        kind=SpanKind.PRODUCER,
    ):
        return await exchange.publish(
            message_builder(row, headers=inject_trace_context()),
            routing_key=row.event_type,
            mandatory=True,
            timeout=timeout_seconds,
        )


class OutboxPublisher:
    """Один цикл Outbox Publisher : выбрать неопубликованные строки
    через `SELECT ... FOR UPDATE SKIP LOCKED` (безопасно при нескольких
    параллельных инстансах воркера), опубликовать через `aio-pika` с
    publisher confirms, проставить `published_at` только при
    `isinstance(result, Basic.Ack)`.

    Строки одного батча выбираются и коммитятся в рамках одной транзакции —
    блокировка держится на весь цикл `run_once`, а не только на первую
    строку, иначе коммит по первой же строке снял бы `FOR UPDATE`-блокировку
    с ещё не обработанных строк того же батча. Если процесс падает после
    `claim` (SELECT ... FOR UPDATE), но до коммита — транзакция не
    коммитится, блокировка снимается вместе с обрывом соединения к
    Postgres, и строка остаётся `published_at IS NULL` для следующего
    цикла/инстанса. Любой исход, отличный
    от `Basic.Ack` (nack, unroutable, timeout, обрыв соединения),
    инкрементирует `attempts` и откладывает следующую попытку через
    экспоненциальный backoff без give-up — строка никогда не помечается
    как «сдавшаяся».
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        exchange: AbstractExchange,
        *,
        batch_size: int = DEFAULT_BATCH_SIZE,
        publish_timeout_seconds: float = DEFAULT_PUBLISH_TIMEOUT_SECONDS,
        message_builder: MessageBuilder = build_message,
        record_batch: Callable[[int, int], None] | None = None,
    ) -> None:
        """Инициализирует паблишер аутбокса.

        Args:
            session_factory: Фабрика асинхронных сессий алхимии.
            exchange (AbstractExchange): Куда кидаем события.
            batch_size (int): Размер пачки при фетче из базы.
            publish_timeout_seconds (float): Таймаут на ack от брокера.
        """
        self._session_factory = session_factory
        self._exchange = exchange
        self._batch_size = batch_size
        self._publish_timeout_seconds = publish_timeout_seconds
        self._message_builder = message_builder
        self._record_batch = record_batch

    async def run_once(self) -> None:
        """Прокручивает один цикл транзакционного аутбокса.

        Берет сессию, фетчит пачку строк под `FOR UPDATE SKIP LOCKED`. Пытается отправить их в RabbitMQ.
        Если брокер подтверждает доставку (Ack), строки помечаются опубликованными.
        Весь батч коммитится в одной транзакции."""
        async with self._session_factory() as session:
            rows = await self._select_unpublished(session)
            published = 0
            for row in rows:
                await self._publish_row(row)
                published += int(row.published_at is not None)
            await session.commit()
        if self._record_batch is not None and rows:
            self._record_batch(published, len(rows) - published)

    async def _select_unpublished(
        self, session: AsyncSession
    ) -> Sequence[OutboxMessage]:
        """Фетчит недоставленные записи с локом.

        Делает `SELECT ... FOR UPDATE SKIP LOCKED` с лимитом `batch_size`. Ищет строки без `published_at`,
        у которых либо `next_attempt_at` еще не настал, либо его нет.

        Args:
            session (AsyncSession): Открытая сессия к БД.

        Returns:
            Sequence[OutboxMessage]: Пачка строк для публикации."""
        stmt = (
            select(OutboxMessage)
            .where(
                OutboxMessage.published_at.is_(None),
                or_(
                    OutboxMessage.next_attempt_at.is_(None),
                    OutboxMessage.next_attempt_at <= func.now(),
                ),
            )
            .order_by(OutboxMessage.id)
            .limit(self._batch_size)
            .with_for_update(skip_locked=True)
        )
        return (await session.scalars(stmt)).all()

    async def _publish_row(self, row: OutboxMessage) -> None:
        """Публикует одну запись в RabbitMQ и хэндлит результат.

        В случае успешного `Basic.Ack` — сетапит `published_at`. В случае Nack,
        сетевой ошибки, таймаута или Unroutable (при mandatory=True) — инкрементит счетчик попыток через `_record_failure`.

        Args:
            row (OutboxMessage): Строка аутбокса."""
        try:
            confirmation = await publish_message(
                self._exchange,
                row,
                timeout_seconds=self._publish_timeout_seconds,
                message_builder=self._message_builder,
            )
        except (
            DeliveryError,
            aio_pika.exceptions.AMQPError,
            TimeoutError,
            ConnectionError,
        ):
            logger.warning(
                "Outbox row %s: публикация не подтверждена брокером",
                row.id,
                exc_info=True,
            )
            self._record_failure(row)
            return
        if not isinstance(confirmation, Basic.Ack):
            logger.warning(
                "Outbox row %s: брокер не прислал Ack (%r)", row.id, confirmation
            )
            self._record_failure(row)
            return
        row.published_at = datetime.now(UTC)

    def _record_failure(self, row: OutboxMessage) -> None:
        """Шедулит ретрай на случай сбоя публикации.

        Инкрементит `attempts` и высчитывает `next_attempt_at` через `compute_backoff`.

        Args:
            row (OutboxMessage): Модель, которую не удалось отправить."""
        row.attempts += 1
        row.next_attempt_at = datetime.now(UTC) + compute_backoff(row.attempts)


class RabbitMqOutboxTransport:
    def __init__(
        self,
        exchange: AbstractExchange,
        *,
        timeout_seconds: float = DEFAULT_PUBLISH_TIMEOUT_SECONDS,
        message_builder: MessageBuilder = build_message,
    ) -> None:
        self._exchange = exchange
        self._timeout_seconds = timeout_seconds
        self._message_builder = message_builder

    async def publish(self, record: OutboxRecord) -> bool:
        try:
            confirmation = await publish_message(
                self._exchange,
                record,
                timeout_seconds=self._timeout_seconds,
                message_builder=self._message_builder,
            )
        except (
            aio_pika.exceptions.AMQPException,
            DeliveryError,
            TimeoutError,
            OSError,
        ):
            return False
        return isinstance(confirmation, Basic.Ack)
