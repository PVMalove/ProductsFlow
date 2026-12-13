from dataclasses import dataclass
from uuid import UUID

from kernel_domain.errors import Error
from kernel_domain.result import Result

from core.application.ports import TelegramGrantPort


@dataclass(frozen=True, slots=True)
class IssueTelegramGrantCommand:
    author_id: UUID


class IssueTelegramGrantCommandHandler:
    def __init__(self, grants: TelegramGrantPort) -> None:
        self._grants = grants

    async def execute(self, command: IssueTelegramGrantCommand) -> Result[str]:
        if not command.author_id.int:
            return Result[str].fail(
                Error.validation("invalid_author", "Некорректный идентификатор автора")
            )
        code = await self._grants.issue(command.author_id)
        if not code:
            return Result[str].fail(
                Error.failure(
                    "telegram_unavailable", "Приём обращений из Telegram недоступен"
                )
            )
        return Result[str].ok(code)
