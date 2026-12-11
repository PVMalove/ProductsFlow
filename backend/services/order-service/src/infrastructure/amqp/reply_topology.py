"""Durable очереди результатов, общие для обоих процессов Order."""

from aio_pika.abc import AbstractChannel, AbstractQueue
from messaging_rabbitmq.topology import declare_topology
from order_contracts.saga import INVENTORY_EVENT_TYPES, PAYMENT_EVENT_TYPES

CUSTOMER_DELETED_EVENT_TYPE = "user.deleted.v1"


async def declare_order_reply_queues(
    channel: AbstractChannel,
) -> tuple[AbstractQueue, AbstractQueue]:
    inventory = await declare_topology(
        channel,
        service_name="order",
        queue_name="order.inventory-events",
        routing_keys=INVENTORY_EVENT_TYPES,
    )
    payment = await declare_topology(
        channel,
        service_name="order",
        queue_name="order.payment-events",
        routing_keys=PAYMENT_EVENT_TYPES,
    )
    return inventory, payment


async def declare_customer_deletion_queue(channel: AbstractChannel) -> AbstractQueue:
    return await declare_topology(
        channel,
        service_name="order",
        queue_name="order.customer-events",
        routing_keys=(CUSTOMER_DELETED_EVENT_TYPE,),
    )
