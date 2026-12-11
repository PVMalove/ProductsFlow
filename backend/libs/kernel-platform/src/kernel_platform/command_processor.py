from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Protocol

from kernel_platform.command_envelope import Command


class CommandTransaction[Session](Protocol):
    def begin(self) -> AbstractAsyncContextManager[Session]: ...

    async def claim(
        self,
        session: Session,
        command: Command,
        trace_context: str | None,  # noqa
    ) -> bool: ...


async def process_command[Session](
    transaction: CommandTransaction[Session],
    handler: Callable[[Session, Command], Awaitable[None]],
    command: Command,
    trace_context: str | None,
) -> None:
    """Commit the inbox claim and local side effects together."""
    async with transaction.begin() as session:
        if await transaction.claim(session, command, trace_context):
            await handler(session, command)
