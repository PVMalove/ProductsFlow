import aio_pika
import pytest
from aio_pika.abc import AbstractChannel
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME
from order_contracts.saga import INVENTORY_EVENT_TYPES, PAYMENT_EVENT_TYPES
from pamqp.commands import Basic

from infrastructure.amqp.reply_topology import declare_order_reply_queues

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_reply_queues_buffer_results_until_saga_worker_starts(
    channel: AbstractChannel, rabbitmq_amqp_url: str
) -> None:
    await declare_order_reply_queues(channel)
    exchange = await channel.get_exchange(EVENTS_EXCHANGE_NAME)
    for event_type in (*INVENTORY_EVENT_TYPES, *PAYMENT_EVENT_TYPES):
        confirmation = await exchange.publish(
            aio_pika.Message(
                event_type.encode(), delivery_mode=aio_pika.DeliveryMode.PERSISTENT
            ),
            routing_key=event_type,
            mandatory=True,
        )
        assert isinstance(confirmation, Basic.Ack)

    async with await aio_pika.connect_robust(rabbitmq_amqp_url) as connection:
        consumer_channel = await connection.channel()
        inventory, payment = await declare_order_reply_queues(consumer_channel)
        for queue, expected in (
            (inventory, INVENTORY_EVENT_TYPES),
            (payment, PAYMENT_EVENT_TYPES),
        ):
            received = []
            for _ in expected:
                message = await queue.get(timeout=5)
                assert message is not None
                async with message.process():
                    received.append(message.body.decode())
            assert tuple(received) == expected
