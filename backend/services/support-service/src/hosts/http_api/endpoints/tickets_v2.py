from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from kernel_platform.http.match import unwrap_result

from contracts.ticket import TicketDetailView, TicketView
from core.application.views import ticket_view
from core.domain.repositories import PageInfo
from hosts.http_api.auth import RequiredActor
from hosts.http_api.dependencies import (
    AddTicketMessageDI,
    ChangeTicketStatusDI,
    CreateTicketDI,
    DeleteTicketMessageDI,
    EditTicketMessageDI,
    GetTicketDetailDI,
    ListAdminTicketsDI,
    ListTicketsDI,
)
from hosts.http_api.problem_route import SupportProblemRoute
from hosts.http_api.schemas import (
    AdminTicketDetailRequest,
    AdminTicketListRequest,
    TicketCreateRequest,
    TicketDetailRequest,
    TicketListRequest,
    TicketMessageCreateRequest,
    TicketMessageDeleteRequest,
    TicketMessageEditRequest,
    TicketStatusChangeRequest,
)

router = APIRouter(
    prefix="/api/v2/tickets", tags=["tickets"], route_class=SupportProblemRoute
)


@dataclass(frozen=True)
class Tickets:
    items: list[TicketView]
    page: PageInfo


@dataclass(frozen=True)
class TicketHistory:
    ticket: TicketDetailView
    messages_page: PageInfo


@router.post("", status_code=201)
async def create_ticket(
    request: TicketCreateRequest,
    actor: RequiredActor,
    handler: CreateTicketDI,
    response: Response,
) -> TicketDetailView:
    ticket = unwrap_result(await handler.execute(request.to_command(actor=actor)))
    response.headers["Location"] = f"/api/v2/tickets/{ticket.id}"
    return ticket


@router.get("")
async def list_tickets(
    request: Annotated[TicketListRequest, Depends()],
    actor: RequiredActor,
    handler: ListTicketsDI,
) -> Tickets:
    page = await handler.execute(request.to_query(actor=actor))
    return Tickets([ticket_view(ticket) for ticket in page.items], page.page_info)


@router.get("/admin")
async def list_admin_tickets(
    request: Annotated[AdminTicketListRequest, Depends()],
    actor: RequiredActor,
    handler: ListAdminTicketsDI,
) -> Tickets:
    page = unwrap_result(await handler.execute(request.to_query(actor=actor)))
    return Tickets([ticket_view(ticket) for ticket in page.items], page.page_info)


@router.get("/admin/{ticket_id}")
async def admin_ticket(
    request: Annotated[AdminTicketDetailRequest, Depends()],
    actor: RequiredActor,
    handler: GetTicketDetailDI,
) -> TicketHistory:
    detail = unwrap_result(await handler.execute(request.to_query(actor=actor)))
    return TicketHistory(detail.view, detail.messages_page_info)


@router.get("/{ticket_id}")
async def ticket(
    request: Annotated[TicketDetailRequest, Depends()],
    actor: RequiredActor,
    handler: GetTicketDetailDI,
) -> TicketHistory:
    detail = unwrap_result(await handler.execute(request.to_query(actor=actor)))
    return TicketHistory(detail.view, detail.messages_page_info)


@router.post("/{ticket_id}/messages", status_code=201)
async def add_message(
    ticket_id: UUID,
    request: TicketMessageCreateRequest,
    actor: RequiredActor,
    handler: AddTicketMessageDI,
) -> TicketView:
    return unwrap_result(
        await handler.execute(request.to_command(ticket_id=ticket_id, actor=actor))
    )


@router.patch("/{ticket_id}/status")
async def change_status(
    ticket_id: UUID,
    request: TicketStatusChangeRequest,
    actor: RequiredActor,
    handler: ChangeTicketStatusDI,
) -> TicketView:
    return unwrap_result(
        await handler.execute(request.to_command(ticket_id=ticket_id, actor=actor))
    )


@router.patch("/{ticket_id}/messages/{message_id}")
async def edit_message(
    ticket_id: UUID,
    message_id: UUID,
    request: TicketMessageEditRequest,
    actor: RequiredActor,
    handler: EditTicketMessageDI,
) -> TicketView:
    return unwrap_result(
        await handler.execute(
            request.to_command(ticket_id=ticket_id, message_id=message_id, actor=actor)
        )
    )


@router.delete("/{ticket_id}/messages/{message_id}", status_code=204)
async def delete_message(
    request: Annotated[TicketMessageDeleteRequest, Depends()],
    actor: RequiredActor,
    handler: DeleteTicketMessageDI,
) -> None:
    unwrap_result(await handler.execute(request.to_command(actor=actor)))
