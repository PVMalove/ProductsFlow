import aio_pika
import pytest
from aio_pika.abc import AbstractRobustConnection
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME
from pamqp.commands import Basic

from hosts.outbox_worker import _declare_user_event_consumer_topology

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_identity_routes_user_events_before_catalog_and_support_workers_start(
    amqp_connection: AbstractRobustConnection,
) -> None:
    async with amqp_connection.channel(on_return_raises=True) as channel:
        await _declare_user_event_consumer_topology(channel)
        exchange = await channel.get_exchange(EVENTS_EXCHANGE_NAME)
        confirmation = await exchange.publish(
            aio_pika.Message(b"projection test"),
            routing_key="user.role_changed.v1",
            mandatory=True,
        )
        assert isinstance(confirmation, Basic.Ack)

        for queue_name in ("catalog.user-events", "support-service.user-events"):
            queue = await channel.get_queue(queue_name)
            message = await queue.get(timeout=5)
            assert message is not None
            async with message.process():
                assert message.body == b"projection test"
