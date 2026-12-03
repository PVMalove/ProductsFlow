import sys
from unittest.mock import AsyncMock, Mock

import pytest

from hosts import migrator


@pytest.mark.parametrize(
    ("argv", "skip_seed", "migrations_expected", "seed_expected"),
    [
        ([], False, True, True),
        ([], True, True, False),
        (["--seed-only"], False, False, True),
    ],
)
def test_migrator_runs_only_the_requested_steps(
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    skip_seed: bool,
    migrations_expected: bool,
    seed_expected: bool,
) -> None:
    migrate = Mock()
    seed = AsyncMock()
    monkeypatch.setattr(sys, "argv", ["hosts.migrator", *argv])
    monkeypatch.setattr(
        migrator.settings,
        "identity_database_url",
        "postgresql+asyncpg://localhost/test",
    )
    monkeypatch.setenv("SKIP_SEED", "true" if skip_seed else "false")
    monkeypatch.setattr(migrator.command, "upgrade", migrate)
    monkeypatch.setattr(migrator, "seed_configured_admin", seed)

    migrator.main()

    assert migrate.call_count == int(migrations_expected)
    if migrations_expected:
        assert migrate.call_args.args[1] == "head"
    assert seed.await_count == int(seed_expected)
