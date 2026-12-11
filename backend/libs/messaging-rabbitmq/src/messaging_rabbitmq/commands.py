"""Addressed, versioned commands transported through RabbitMQ."""

import json
from collections.abc import Awaitable, Callable
from typing import cast

from aio_pika import DeliveryMode, Message
from aio_pika.abc import (
    AbstractExchange,
    AbstractIncomingMessage,
    AbstractQueue,
    ConsumerTag,
    HeadersType,
)
from kernel_platform.command_envelope import Command as Command
from kernel_platform.command_processor import process_command
from observability_core.trace_context import inject_trace_context, w3c_carrier
from opentelemetry import trace
from opentelemetry.trace import SpanKind
from persistence_postgres.inbox import PostgresCommandTransaction
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from messaging_rabbitmq.consumer import consume

CommandHandler = Callable[[AsyncSession, Command], Awaitable[None]]


def command_from_message(message: AbstractIncomingMessage) -> Command:
    """Validates and decodes the transport envelope into a command."""
    return Command.parse(message.body, message.message_id, message.type)


def build_command_message(
    command: Command, headers: HeadersType | None = None
) -> Message:
    """Builds a persistent AMQP message carrying the active W3C context."""
    return Message(
        body=command.serialize(),
        message_id=str(command.command_id),
        content_type="application/json",
        delivery_mode=DeliveryMode.PERSISTENT,
        type=command.command_type,
        headers=headers
        if headers is not None
        else cast(HeadersType, inject_trace_context()),
    )


async def publish_command(
    exchange: AbstractExchange,
    command: Command,
    *,
    timeout_seconds: float,
    message_builder: Callable[[Command, HeadersType], Message] = build_command_message,
) -> object:
    """Publishes a command under a producer span to its exact routing key."""
    tracer = trace.get_tracer(__name__)
    with tracer.start_as_current_span("publish_command", kind=SpanKind.PRODUCER):
        return await exchange.publish(
            message_builder(command, cast(HeadersType, inject_trace_context())),
            routing_key=command.command_type,
            mandatory=True,
            timeout=timeout_seconds,
        )


async def consume_command(
    queue: AbstractQueue,
    session_factory: async_sessionmaker[AsyncSession],
    handler: CommandHandler,
    *,
    decode: Callable[[AbstractIncomingMessage], Command] = command_from_message,
) -> ConsumerTag:
    """Consumes commands idempotently and commits inbox plus local effects.

    A successful insert into ``inbox_messages`` claims the command.  The
    handler receives exactly that transaction's session, so its business
    mutation and any outbox rows either commit with the inbox row or all roll
    back together.  A duplicate claim is a successful no-op and the shared
    AMQP consumer ACKs it.
    """

    async def handle(message: AbstractIncomingMessage) -> None:
        command = decode(message)
        trace_carrier = w3c_carrier(dict(message.headers))
        trace_context = (
            json.dumps(trace_carrier, separators=(",", ":")) if trace_carrier else None
        )
        await process_command(
            PostgresCommandTransaction(session_factory),
            handler,
            command,
            trace_context,
        )

    return await consume(queue, handle, prefetch_count=1)
