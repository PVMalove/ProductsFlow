from typing import Annotated

from fastapi import Depends, Request

from core.application.commands import (
    AddTicketMessageCommandHandler,
    ChangeTicketStatusCommandHandler,
    CreateTicketCommandHandler,
    DeleteTicketMessageCommandHandler,
    EditTicketMessageCommandHandler,
)
from core.application.queries import (
    GetTicketDetailQueryHandler,
    ListAdminTicketsQueryHandler,
    ListTicketsQueryHandler,
)
from core.domain.unit_of_work import SupportUnitOfWork
from hosts.http_api.session import DbSessionDI, TicketListSessionDI
from infrastructure.board_signals import BoardSignals
from infrastructure.db.ticket_repository import TicketRepository
from infrastructure.db.unit_of_work import SqlSupportUnitOfWork


def get_support_uow(session: DbSessionDI, request: Request) -> SupportUnitOfWork:
    signals: BoardSignals | None = getattr(request.app.state, "board_signals", None)
    return SqlSupportUnitOfWork(session, on_commit=signals.changed if signals else None)


SupportUnitOfWorkDI = Annotated[SupportUnitOfWork, Depends(get_support_uow)]


def get_create_ticket_handler(uow: SupportUnitOfWorkDI) -> CreateTicketCommandHandler:
    return CreateTicketCommandHandler(uow)


CreateTicketDI = Annotated[
    CreateTicketCommandHandler, Depends(get_create_ticket_handler)
]


def get_add_ticket_message_handler(
    uow: SupportUnitOfWorkDI,
) -> AddTicketMessageCommandHandler:
    return AddTicketMessageCommandHandler(uow)


AddTicketMessageDI = Annotated[
    AddTicketMessageCommandHandler, Depends(get_add_ticket_message_handler)
]


def get_change_ticket_status_handler(
    uow: SupportUnitOfWorkDI,
) -> ChangeTicketStatusCommandHandler:
    return ChangeTicketStatusCommandHandler(uow)


ChangeTicketStatusDI = Annotated[
    ChangeTicketStatusCommandHandler, Depends(get_change_ticket_status_handler)
]


def get_edit_ticket_message_handler(
    uow: SupportUnitOfWorkDI,
) -> EditTicketMessageCommandHandler:
    return EditTicketMessageCommandHandler(uow)


EditTicketMessageDI = Annotated[
    EditTicketMessageCommandHandler, Depends(get_edit_ticket_message_handler)
]


def get_delete_ticket_message_handler(
    uow: SupportUnitOfWorkDI,
) -> DeleteTicketMessageCommandHandler:
    return DeleteTicketMessageCommandHandler(uow)


DeleteTicketMessageDI = Annotated[
    DeleteTicketMessageCommandHandler, Depends(get_delete_ticket_message_handler)
]


def get_ticket_detail_handler(session: DbSessionDI) -> GetTicketDetailQueryHandler:
    return GetTicketDetailQueryHandler(TicketRepository(session))


GetTicketDetailDI = Annotated[
    GetTicketDetailQueryHandler, Depends(get_ticket_detail_handler)
]


def get_list_tickets_handler(session: TicketListSessionDI) -> ListTicketsQueryHandler:
    return ListTicketsQueryHandler(TicketRepository(session))


def get_list_admin_tickets_handler(
    session: TicketListSessionDI,
) -> ListAdminTicketsQueryHandler:
    return ListAdminTicketsQueryHandler(TicketRepository(session))


ListTicketsDI = Annotated[ListTicketsQueryHandler, Depends(get_list_tickets_handler)]
ListAdminTicketsDI = Annotated[
    ListAdminTicketsQueryHandler, Depends(get_list_admin_tickets_handler)
]
