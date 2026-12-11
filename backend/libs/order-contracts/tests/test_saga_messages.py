from dataclasses import replace
from uuid import UUID

from order_contracts.saga_messages import (
    OrderInventoryCommand,
    OrderSagaCommand,
    OrderSagaCommandKind,
    StartOrderSaga,
)


def test_idempotency_matches_csharp_and_versions_inventory_release() -> None:
    order = UUID(int=1)
    authorization = UUID(int=2)
    command = OrderSagaCommand(
        order, OrderSagaCommandKind.CAPTURE_PAYMENT, None, 100, None, authorization, 7
    )
    assert (
        command.idempotency_key == f"{order.hex}:CapturePayment:{authorization.hex}:0"
    )
    assert (
        replace(command, compensation_version=8).idempotency_key
        == command.idempotency_key
    )

    release = OrderInventoryCommand(
        order, OrderSagaCommandKind.RELEASE_INVENTORY, None, 7
    )
    assert release.idempotency_key == f"{order.hex}:ReleaseInventory:7"
    assert (
        replace(release, compensation_version=8).idempotency_key
        != release.idempotency_key
    )


def test_saga_command_repr_hides_payment_method_token() -> None:
    start = StartOrderSaga(UUID(int=1), (), "test-payment-token")
    authorize = OrderSagaCommand(
        start.correlation_id,
        OrderSagaCommandKind.AUTHORIZE_PAYMENT,
        None,
        100,
        start.payment_method_token,
        None,
    )
    assert start.payment_method_token not in repr(start)
    assert start.payment_method_token not in repr(authorize)
