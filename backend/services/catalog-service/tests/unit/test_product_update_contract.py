import uuid
from decimal import Decimal

from core.application.commands import UpdateProductCommand
from core.application.ports import Actor
from hosts.http_api.schemas import ProductUpdateRequest


def test_product_update_request_to_command_carries_path_id_and_actor() -> None:
    actor = Actor(user_id=uuid.uuid4(), token="token")
    product_id = uuid.uuid4()
    request = ProductUpdateRequest(price=Decimal("42.0"))

    command = request.to_command(product_id=product_id, actor=actor)

    assert command == UpdateProductCommand(
        product_id=product_id, actor=actor, price=Decimal("42.0")
    )
