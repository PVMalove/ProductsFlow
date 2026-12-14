"""Apply C# Order saga replies from Kafka with commit-after-inbox semantics."""

import asyncio
import json
import logging
from uuid import UUID

from aiokafka import AIOKafkaProducer
from aiokafka.errors import KafkaError
from messaging_kafka.codec import (
    KafkaEnvelope,
    dead_letter_topic,
    deterministic_outbox_event_id,
    encode_dead_letter,
    try_decode,
)
from messaging_kafka.consumer import KafkaRecord, consume_cooperatively
from messaging_kafka.outbox import kafka_broker, open_producer
from order_contracts.saga import (
    AUTHORIZATION_TIMED_OUT_EVENT_TYPE,
    AUTHORIZED_EVENT_TYPE,
    DECLINED_EVENT_TYPE,
    INVENTORY_EVENT_TYPES,
    PAYMENT_EVENT_TYPES,
    RESERVED_EVENT_TYPE,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from hosts.saga_worker.commands.inbox import (
    INVENTORY_SOURCE,
    PAYMENT_SOURCE,
    ParsedEvent,
    apply_reply,
)
from hosts.saga_worker.commands.inventory_event_handler import parse_inventory_reply
from hosts.saga_worker.commands.payment_event_handler import parse_payment_reply
from infrastructure.kafka.telemetry import record_dead_letter, record_reply
from settings import Settings

logger = logging.getLogger(__name__)

_AUTHORIZATION_OUTCOMES = {
    "authorized": AUTHORIZED_EVENT_TYPE,
    "timed_out": AUTHORIZATION_TIMED_OUT_EVENT_TYPE,
    "timedout": AUTHORIZATION_TIMED_OUT_EVENT_TYPE,
    "declined": DECLINED_EVENT_TYPE,
}


def parse_reply(
    envelope: KafkaEnvelope, payment_method_token: str
) -> tuple[str, ParsedEvent, int | UUID] | None:
    event_type = envelope.event_type
    if event_type in INVENTORY_EVENT_TYPES:
        source = INVENTORY_SOURCE
    elif event_type in PAYMENT_EVENT_TYPES:
        source = PAYMENT_SOURCE
    else:
        return None

    order_id = UUID(envelope.partition_key)
    payload = json.loads(envelope.payload_json)
    if not order_id.int or not isinstance(payload, dict):
        raise ValueError("Expected an order ID and a JSON object")
    for field in ("order_id", "correlation_id"):
        if field in payload and UUID(str(payload[field])) != order_id:
            raise ValueError("Kafka order ID and reply payload differ")

    if source == INVENTORY_SOURCE:
        payload["order_id"] = str(order_id)
        if event_type == RESERVED_EVENT_TYPE and "confirmed_lines" not in payload:
            confirmed_ids = payload.get("confirmed_product_ids")
            if not isinstance(confirmed_ids, list):
                raise ValueError("Missing confirmed products")
            payload["confirmed_lines"] = [
                {"product_id": product_id} for product_id in confirmed_ids
            ]
        if isinstance(reason := payload.get("reason"), str):
            payload["reason"] = reason.lower()
        event = parse_inventory_reply(
            event_type, json.dumps(payload).encode(), payment_method_token
        )
    else:
        payload["correlation_id"] = str(order_id)
        payload.setdefault("authorization_id", payload.get("payment_authorization_id"))
        payload.setdefault("causation_id", str(envelope.event_id))
        if event_type == AUTHORIZED_EVENT_TYPE and isinstance(
            outcome := payload.get("outcome"), str
        ):
            event_type = _AUTHORIZATION_OUTCOMES.get(
                outcome.lower(), DECLINED_EVENT_TYPE
            )
        if event_type in (DECLINED_EVENT_TYPE, AUTHORIZATION_TIMED_OUT_EVENT_TYPE):
            payload["authorization_id"] = payload["authorization_id"] or str(
                UUID(int=0)
            )
        if (
            event_type == AUTHORIZED_EVENT_TYPE
            and not UUID(str(payload["authorization_id"])).int
        ):
            raise ValueError("Successful authorization requires a payment ID")
        event = parse_payment_reply(event_type, json.dumps(payload).encode())

    outbox_id = payload.get("outbox_id")
    message_id: int | UUID = envelope.event_id
    if (
        type(outbox_id) is int
        and 0 < outbox_id < 2**63
        and deterministic_outbox_event_id(outbox_id, order_id, envelope.event_type)
        == envelope.event_id
    ):
        message_id = outbox_id
    return source, event, message_id


async def process_reply(
    record: KafkaRecord,
    producer: AIOKafkaProducer,
    sessions: async_sessionmaker[AsyncSession],
    payment_method_token: str,
) -> None:
    envelope, invalid = try_decode(
        record.key,
        record.value,
        record.headers,
        record.timestamp,
        aggregate_id_header="order-id",
    )
    if envelope is not None:
        try:
            reply = parse_reply(envelope, payment_method_token)
        except TypeError, ValueError:
            invalid = "invalid_saga_reply_payload"
        else:
            if reply is not None:
                source, event, message_id = reply
                try:
                    await apply_reply(
                        sessions, event, source=source, message_id=message_id
                    )
                except Exception:
                    record_reply(record.topic, envelope.event_type, "failure")
                    raise
                record_reply(record.topic, envelope.event_type, "success")
            return

    reason = invalid or "invalid_envelope"
    wire = encode_dead_letter(record.topic, record.key, record.value or b"", reason)
    async with asyncio.timeout(10):
        await producer.send_and_wait(
            dead_letter_topic(record.topic),
            wire.value,
            key=wire.key,
            headers=list(wire.headers),
        )
    record_dead_letter(record.topic, reason)


async def consume_kafka_replies(
    sessions: async_sessionmaker[AsyncSession], options: Settings
) -> None:
    if not options.order_kafka_bootstrap_servers.strip():
        raise ValueError("Order Kafka replies require ORDER_KAFKA_BOOTSTRAP_SERVERS")
    broker = kafka_broker(
        options.order_kafka_bootstrap_servers,
        options.order_kafka_ca_file,
        production=options.app_env.lower() in {"prod", "production"},
        allow_plaintext=options.order_kafka_allow_plaintext,
    )
    while True:
        try:
            async with open_producer(broker) as producer:

                async def process(record: KafkaRecord) -> None:
                    await process_reply(
                        record, producer, sessions, options.order_payment_method_token
                    )

                await consume_cooperatively(
                    broker,
                    topic=options.order_kafka_saga_replies_topic,
                    group_id=options.order_kafka_saga_replies_group,
                    ca_file=options.order_kafka_ca_file,
                    process=process,
                )
        except KafkaError, ConnectionError, SQLAlchemyError, TimeoutError:
            logger.exception("Order Kafka replies restarting from committed offsets")
            await asyncio.sleep(options.order_outbox_poll_interval_seconds)
