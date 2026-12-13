from dataclasses import dataclass
from uuid import UUID

from kernel_domain.errors import Error
from kernel_domain.result import Result

from contracts.intake import IntakeView
from core.application.ports import IntakePort


@dataclass(frozen=True, slots=True)
class GetSupportIntakeQuery:
    intake_id: UUID
    author_id: UUID


class GetSupportIntakeQueryHandler:
    def __init__(self, intakes: IntakePort) -> None:
        self._intakes = intakes

    async def execute(self, query: GetSupportIntakeQuery) -> Result[IntakeView]:
        view = await self._intakes.get(query.intake_id, query.author_id)
        if view is None:
            return Result[IntakeView].fail(
                Error.not_found("intake_not_found", "Обращение не найдено")
            )
        return Result[IntakeView].ok(view)
