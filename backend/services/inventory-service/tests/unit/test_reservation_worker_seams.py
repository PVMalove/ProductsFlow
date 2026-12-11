from core.container import build_container
from hosts.saga_worker.commands.reservation_commands import build_command_handlers
from settings import settings


def test_reservation_command_handlers_cover_reserve_release_and_allocate() -> None:
    assert set(build_command_handlers(build_container(settings))) == {
        "inventory.reserve.v1",
        "inventory.release.v1",
        "inventory.allocate.v1",
    }
