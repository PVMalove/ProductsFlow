import pytest

from core.domain.entities.user import User
from core.domain.events import UserRegistered
from core.domain.role import Role
from core.domain.value_objects.email import Email
from core.domain.value_objects.user_id import UserId


def _email(value: str) -> Email:
    return Email.create(value).value


def test_register_succeeds_with_an_active_user_role() -> None:
    result = User.register(_email("user@example.com"), "some-password-hash")

    assert result.is_ok
    user = result.value
    assert user.is_active is True
    assert user.role == Role.USER
    assert user.email == _email("user@example.com")
    assert user.password_hash == "some-password-hash"


def test_register_pulls_a_user_registered_event_with_the_new_id_and_email() -> None:
    result = User.register(_email("user@example.com"), "some-password-hash")
    user = result.value

    events = user.pull_events()

    assert len(events) == 1
    event = events[0]
    assert isinstance(event, UserRegistered)
    assert event.user_id == user.id
    assert event.email == _email("user@example.com")


def test_user_registered_event_implements_the_outbox_contract() -> None:
    result = User.register(_email("user@example.com"), "some-password-hash")
    event = result.value.pull_events()[0]

    assert isinstance(event, UserRegistered)
    assert event.event_type == "user.registered.v1"
    assert event.aggregate_type == "User"
    assert event.aggregate_id() == result.value.id.value
    assert event.to_payload() == {
        "user_id": str(result.value.id.value),
        "email": "user@example.com",
    }
    assert event.email == _email("user@example.com")


def test_public_constructor_builds_a_snapshot_without_registration_event() -> None:
    email = _email("user@example.com")
    user_id = UserId.new_id()
    user = User(
        user_id, email=email, password_hash="hash", role=Role.USER, is_active=True
    )

    assert user.id == user_id
    assert user.email == email
    assert user.pull_events() == []

    with pytest.raises(ValueError, match="deleted user"):
        User(
            user_id,
            email=email,
            password_hash="hash",
            role=Role.USER,
            is_active=True,
            is_deleted=True,
        )
