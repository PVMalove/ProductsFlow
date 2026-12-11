from kernel_domain.enumeration import Enumeration


class OrderFailureReason(Enumeration):
    NO_ITEMS_AVAILABLE = (1, "NO_ITEMS_AVAILABLE", False, False)
    PAYMENT_DECLINED = (2, "PAYMENT_DECLINED", True, False)
    PAYMENT_TIMED_OUT = (3, "PAYMENT_TIMED_OUT", True, False)
    CANCELLED_BY_CUSTOMER = (4, "CANCELLED_BY_CUSTOMER", True, True)
    RESERVATION_EXPIRED = (5, "RESERVATION_EXPIRED", False, False)

    def __init__(
        self,
        _id: int,
        _name: str,
        requires_compensation: bool,
        is_customer_initiated: bool,
    ) -> None:
        self.requires_compensation = requires_compensation
        self.is_customer_initiated = is_customer_initiated
