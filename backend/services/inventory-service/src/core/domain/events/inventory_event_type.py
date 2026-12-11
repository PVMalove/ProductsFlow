from kernel_domain.enumeration import Enumeration

DEFAULT_INVENTORY_EVENTS_TOPIC = "productsflow.inventory.events.v1"


class InventoryEventType(Enumeration):
    STOCK_ADJUSTED = (1, "inventory.adjusted.v1", "Inventory")
    RESERVATION_CREATED = (2, "inventory.reserved.v1", "Reservation")
    RESERVATION_ALLOCATED = (3, "inventory.allocated.v1", "Reservation")
    RESERVATION_RELEASED = (4, "inventory.released.v1", "Reservation")

    def __init__(self, _id: int, _name: str, aggregate_type: str) -> None:
        self.aggregate_type = aggregate_type

    @property
    def topic(self) -> str:
        return DEFAULT_INVENTORY_EVENTS_TOPIC
