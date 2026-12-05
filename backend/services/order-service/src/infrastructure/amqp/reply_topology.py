"""Durable очереди результатов, общие для обоих процессов Order."""

from aio_pika.abc import AbstractChannel, AbstractQueue
from kernel_platform.topology import declare_topology

CUSTOMER_DELETED_EVENT_TYPE = "user.deleted.v1"

RESERVED_EVENT_TYPE = "inventory.reserved.v1"
RELEASED_EVENT_TYPE = "inventory.released.v1"
ALLOCATED_EVENT_TYPE = "inventory.allocated.v1"
INVENTORY_EVENT_TYPES = (RESERVED_EVENT_TYPE, RELEASED_EVENT_TYPE, ALLOCATED_EVENT_TYPE)

AUTHORIZED_EVENT_TYPE = "payment.authorized.v1"
DECLINED_EVENT_TYPE = "payment.authorization_declined.v1"
AUTHORIZATION_TIMED_OUT_EVENT_TYPE = "payment.authorization_timed_out.v1"
CAPTURED_EVENT_TYPE = "payment.captured.v1"
CAPTURE_UNKNOWN_EVENT_TYPE = "payment.capture_unknown.v1"
CAPTURE_NOT_FOUND_EVENT_TYPE = "payment.capture_not_found.v1"
VOIDED_EVENT_TYPE = "payment.voided.v1"
PAYMENT_EVENT_TYPES = (
    AUTHORIZED_EVENT_TYPE,
    DECLINED_EVENT_TYPE,
    AUTHORIZATION_TIMED_OUT_EVENT_TYPE,
    CAPTURED_EVENT_TYPE,
    CAPTURE_UNKNOWN_EVENT_TYPE,
    CAPTURE_NOT_FOUND_EVENT_TYPE,
    VOIDED_EVENT_TYPE,
)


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
