from kernel_domain.enumeration import Enumeration


class ProductEventType(Enumeration):
    CREATED = (1, "product.created.v2", True, False, True)
    IMPORTED = (2, "product.imported.v1", True, False, False)
    UPDATED = (3, "product.updated.v2", False, False, True)
    ACTIVATED = (4, "product.activated.v2", False, False, True)
    DEACTIVATED = (5, "product.deactivated.v2", False, False, True)
    DELETED = (6, "product.deleted.v2", False, True, True)

    def __init__(
        self,
        _id: int,
        _name: str,
        is_initial: bool,
        is_terminal: bool,
        publishes_to_outbox: bool,
    ) -> None:
        self.is_initial = is_initial
        self.is_terminal = is_terminal
        self.publishes_to_outbox = publishes_to_outbox
