import logging
import uuid
from dataclasses import dataclass

from core.domain.unit_of_work import SupportUnitOfWork

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProcessUserDeletionCommand:
    message_id: int
    user_id: uuid.UUID


class ProcessUserDeletionCommandHandler:
    """Применяет удаление пользователя через транзакционный порт support."""

    def __init__(self, uow: SupportUnitOfWork) -> None:
        self._uow = uow

    async def execute(self, command: ProcessUserDeletionCommand) -> bool:
        async with self._uow:
            processed = await self._uow.tickets.process_user_deleted(
                message_id=command.message_id,
                user_id=command.user_id,
            )
            if processed:
                await self._uow.commit()
        if processed:
            logger.info(
                "Обработано удаление пользователя: user_id=%s message_id=%s",
                command.user_id,
                command.message_id,
            )
        else:
            logger.warning(
                "Удаление пользователя не обработано "
                "(дубликат/неизвестное сообщение): user_id=%s message_id=%s",
                command.user_id,
                command.message_id,
            )
        return processed
