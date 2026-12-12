"""Cooperative consumption shared with the C# librdkafka workers."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from confluent_kafka import KafkaException
from confluent_kafka.aio import AIOConsumer

from messaging_kafka.outbox import BrokerOptions


@dataclass(frozen=True)
class KafkaRecord:
    topic: str
    key: bytes | None
    value: bytes | None
    headers: list[tuple[str, bytes | None]]
    timestamp: int | None


async def consume_cooperatively(
    broker: BrokerOptions,
    *,
    topic: str,
    group_id: str,
    ca_file: str,
    process: Callable[[KafkaRecord], Awaitable[None]],
) -> None:
    config = {
        "bootstrap.servers": broker["bootstrap_servers"],
        "security.protocol": broker["security_protocol"].lower(),
        "group.id": group_id,
        "group.protocol": "classic",
        "partition.assignment.strategy": "cooperative-sticky",
        "enable.auto.commit": False,
        "enable.auto.offset.store": False,
        "isolation.level": "read_committed",
        "auto.offset.reset": "earliest",
    }
    if ca_file and broker["security_protocol"] == "SSL":
        config["ssl.ca.location"] = ca_file

    try:
        consumer = AIOConsumer(config)
        try:
            await consumer.subscribe([topic])
            while True:
                message = await consumer.poll(timeout=1)
                if message is None:
                    continue
                if error := message.error():
                    raise KafkaException(error)
                _, timestamp = message.timestamp()
                await process(
                    KafkaRecord(
                        message.topic(),
                        message.key(),
                        message.value(),
                        message.headers() or [],
                        timestamp if timestamp >= 0 else None,
                    )
                )
                committed = await consumer.commit(message=message, asynchronous=False)
                for partition in committed or ():
                    if partition.error is not None:
                        raise KafkaException(partition.error)
        finally:
            await consumer.close()
    except KafkaException as error:
        raise ConnectionError("Kafka consumer needs to rejoin its group") from error
