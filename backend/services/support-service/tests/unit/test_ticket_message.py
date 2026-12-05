import uuid

import pytest

from core.domain.entities.ticket_message import TicketMessage
from core.domain.value_objects.ticket_id import TicketId


def _message(**overrides: object) -> TicketMessage:
    defaults: dict[str, object] = {
        "id": uuid.uuid4(),
        "ticket_id": TicketId.new_id(),
        "author_id": uuid.uuid4(),
        "body": "Hello",
    }
    defaults.update(overrides)
    result = TicketMessage.create(**defaults)  # type: ignore[arg-type]
    assert result.is_ok
    return result.value


def test_public_message_constructor_checks_body() -> None:
    message = TicketMessage(
        id=uuid.uuid4(),
        ticket_id=TicketId.new_id(),
        author_id=None,
        body="Hello",
    )
    assert message.body == "Hello"

    with pytest.raises(ValueError, match="message body"):
        TicketMessage(
            id=uuid.uuid4(),
            ticket_id=message.ticket_id,
            author_id=None,
            body=" ",
        )


def test_ticket_message_edit_updates_body() -> None:
    message = _message()

    result = message.edit("Updated body")

    assert result.is_ok
    assert message.body == "Updated body"


def test_ticket_message_edit_rejects_system_messages() -> None:
    message = _message(is_system=True)

    result = message.edit("Updated body")

    assert result.is_err
    assert result.error.code == "message_immutable"
    assert message.body == "Hello"


def test_ticket_message_edit_rejects_already_deleted_messages() -> None:
    message = _message()
    assert message.delete().is_ok

    result = message.edit("Updated body")

    assert result.is_err
    assert result.error.code == "message_already_deleted"


def test_ticket_message_delete_soft_deletes_body() -> None:
    message = _message()

    result = message.delete()

    assert result.is_ok
    assert message.is_deleted is True
    assert message.body == "[Сообщение удалено]"


def test_ticket_message_delete_rejects_system_messages() -> None:
    message = _message(is_system=True)

    result = message.delete()

    assert result.is_err
    assert result.error.code == "message_immutable"
    assert message.is_deleted is False


def test_ticket_message_delete_rejects_already_deleted_messages() -> None:
    message = _message()
    assert message.delete().is_ok

    result = message.delete()

    assert result.is_err
    assert result.error.code == "message_already_deleted"


@pytest.mark.parametrize("body", ["", " ", "x" * 10_001])
def test_ticket_message_create_rejects_invalid_body_without_raising(body: str) -> None:
    result = TicketMessage.create(
        id=uuid.uuid4(), ticket_id=TicketId.new_id(), author_id=uuid.uuid4(), body=body
    )

    assert result.is_err
    assert result.error.code == "invalid_body"
    assert result.error.invalid_field == "body"


def test_ticket_message_edit_rejects_invalid_body_without_mutating_state() -> None:
    message = _message()

    result = message.edit(" ")

    assert result.is_err
    assert result.error.code == "invalid_body"
    assert message.body == "Hello"
