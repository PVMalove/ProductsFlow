"""RabbitMQ routing keys shared by Order, Inventory, and Payment."""

RESERVE_COMMAND_TYPE = "inventory.reserve.v1"
AUTHORIZE_COMMAND_TYPE = "payment.authorize.v1"
RELEASE_COMMAND_TYPE = "inventory.release.v1"
ALLOCATE_COMMAND_TYPE = "inventory.allocate.v1"
CAPTURE_COMMAND_TYPE = "payment.capture.v1"
LOOKUP_CAPTURE_COMMAND_TYPE = "payment.lookup_capture.v1"
VOID_COMMAND_TYPE = "payment.void.v1"
INVENTORY_COMMAND_TYPES = (
    RESERVE_COMMAND_TYPE,
    ALLOCATE_COMMAND_TYPE,
    RELEASE_COMMAND_TYPE,
)
# Все типы, которые order-worker публикует — для объявления command-топологии.
COMMAND_TYPES = (
    RESERVE_COMMAND_TYPE,
    AUTHORIZE_COMMAND_TYPE,
    RELEASE_COMMAND_TYPE,
    ALLOCATE_COMMAND_TYPE,
    CAPTURE_COMMAND_TYPE,
    LOOKUP_CAPTURE_COMMAND_TYPE,
    VOID_COMMAND_TYPE,
)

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
