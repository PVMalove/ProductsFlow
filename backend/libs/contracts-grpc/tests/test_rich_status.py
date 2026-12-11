from contracts_grpc.rich_status import (
    STATUS_DETAILS_KEY,
    encode_error_info,
    read_error_reason,
)


def test_typed_grpc_error_does_not_cross_service_domains() -> None:
    payload = encode_error_info(9, "ORDER_CONFLICT", domain="productsflow.order.v1")
    metadata = [(STATUS_DETAILS_KEY, payload)]
    assert (
        read_error_reason(metadata, domain="productsflow.order.v1") == "ORDER_CONFLICT"
    )
    assert read_error_reason(metadata, domain="productsflow.identity.v1") is None
    assert (
        read_error_reason(
            [(STATUS_DETAILS_KEY, b"\xff")], domain="productsflow.order.v1"
        )
        is None
    )
