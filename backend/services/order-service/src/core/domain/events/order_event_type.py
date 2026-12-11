from kernel_domain.enumeration import Enumeration

DEFAULT_ORDER_EVENTS_TOPIC = "productsflow.order.events.v1"


class OrderEventType(Enumeration):
    COMPLETED = (1, "order.completed.v1", DEFAULT_ORDER_EVENTS_TOPIC, 1)

    def __init__(
        self, _id: int, _name: str, default_topic: str, schema_version: int
    ) -> None:
        self.default_topic = default_topic
        self.schema_version = schema_version
