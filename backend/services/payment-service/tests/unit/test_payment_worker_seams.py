from core.container import build_container
from hosts.saga_worker.commands.payment_commands import build_command_handlers
from settings import settings


def test_payment_command_handlers_cover_authorize_void_capture_and_lookup() -> None:
    assert set(build_command_handlers(build_container(settings))) == {
        "payment.authorize.v1",
        "payment.void.v1",
        "payment.capture.v1",
        "payment.lookup_capture.v1",
    }
