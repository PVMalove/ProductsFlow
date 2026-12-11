from contracts_grpc.money_pb2 import Money

from order_contracts.order_customer_pb2 import DESCRIPTOR, CheckoutRequest


def test_checkout_keeps_shared_money_and_versioned_service_name() -> None:
    request = CheckoutRequest(expected_total=Money(amount_minor=1500, currency="RUB"))
    decoded = CheckoutRequest.FromString(request.SerializeToString())
    assert decoded.expected_total == Money(amount_minor=1500, currency="RUB")
    assert DESCRIPTOR.services_by_name["OrderCustomerService"].full_name == (
        "productsflow.order.v1.OrderCustomerService"
    )
