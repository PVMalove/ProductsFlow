import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status
from kernel_domain.result import Result
from kernel_platform.http.envelope import ApiResponse
from kernel_platform.http.match import match_created, match_result, unwrap_result

from contracts.ticket import TicketDetailView, TicketView
from core.application.commands import (
    AddTicketMessageCommand,
    ChangeTicketStatusCommand,
    CreateTicketCommand,
    DeleteTicketMessageCommand,
    EditTicketMessageCommand,
)
from core.application.queries import (
    GetTicketDetailQuery,
    ListAdminTicketsQuery,
    ListTicketsQuery,
    TicketDetail,
)
from core.application.views import ticket_view
from core.domain.repositories import PageInfo, TicketPage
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

router = APIRouter(prefix="/api/v1/tickets", tags=["tickets"])


@router.post(
    "",
    response_model=ApiResponse[TicketDetailView],
    status_code=status.HTTP_201_CREATED,
)
async def create_ticket(
    request: TicketCreateRequest, actor: RequiredActor, handler: CreateTicketDI
) -> ApiResponse[TicketDetailView]:
    command: CreateTicketCommand = request.to_command(actor=actor)
    result: Result[TicketDetailView] = await handler.execute(command)
    return match_created(result)


@router.get("", response_model=ApiResponse[list[TicketView]])
async def list_tickets(
    request: Annotated[TicketListRequest, Depends()],
    actor: RequiredActor,
    handler: ListTicketsDI,
) -> ApiResponse[list[TicketView]]:
    query: ListTicketsQuery = request.to_query(actor=actor)
    page: TicketPage = await handler.execute(query)
    return ApiResponse(
        data=[ticket_view(ticket) for ticket in page.items],
        meta=_page_meta(page.page_info),
    )


@router.get("/admin", response_model=ApiResponse[list[TicketView]])
async def list_admin_tickets(
    request: Annotated[AdminTicketListRequest, Depends()],
    actor: RequiredActor,
    handler: ListAdminTicketsDI,
) -> ApiResponse[list[TicketView]]:
    query: ListAdminTicketsQuery = request.to_query(actor=actor)
    page: TicketPage = unwrap_result(await handler.execute(query))
    return ApiResponse(
        data=[ticket_view(ticket) for ticket in page.items],
        meta=_page_meta(page.page_info),
    )


@router.get("/admin/{ticket_id}", response_model=ApiResponse[TicketDetailView])
async def get_admin_ticket_detail(
    request: Annotated[AdminTicketDetailRequest, Depends()],
    actor: RequiredActor,
    handler: GetTicketDetailDI,
) -> ApiResponse[TicketDetailView]:
    query: GetTicketDetailQuery = request.to_query(actor=actor)
    detail: TicketDetail = unwrap_result(await handler.execute(query))
    return ApiResponse(data=detail.view, meta=_page_meta(detail.messages_page_info))


@router.post(
    "/{ticket_id}/messages",
    response_model=ApiResponse[TicketView],
    status_code=status.HTTP_201_CREATED,
)
async def add_ticket_message(
    ticket_id: uuid.UUID,
    request: TicketMessageCreateRequest,
    actor: RequiredActor,
    handler: AddTicketMessageDI,
) -> ApiResponse[TicketView]:
    command: AddTicketMessageCommand = request.to_command(
        ticket_id=ticket_id, actor=actor
    )
    result: Result[TicketView] = await handler.execute(command)
    return match_created(result)


@router.patch("/{ticket_id}/status", response_model=ApiResponse[TicketView])
async def change_ticket_status(
    ticket_id: uuid.UUID,
    request: TicketStatusChangeRequest,
    actor: RequiredActor,
    handler: ChangeTicketStatusDI,
) -> ApiResponse[TicketView]:
    command: ChangeTicketStatusCommand = request.to_command(
        ticket_id=ticket_id, actor=actor
    )
    result: Result[TicketView] = await handler.execute(command)
    return match_result(result)


@router.patch(
    "/{ticket_id}/messages/{message_id}", response_model=ApiResponse[TicketView]
)
async def edit_ticket_message(
    ticket_id: uuid.UUID,
    message_id: uuid.UUID,
    request: TicketMessageEditRequest,
    actor: RequiredActor,
    handler: EditTicketMessageDI,
) -> ApiResponse[TicketView]:
    command: EditTicketMessageCommand = request.to_command(
        ticket_id=ticket_id, message_id=message_id, actor=actor
    )
    result: Result[TicketView] = await handler.execute(command)
    return match_result(result)


@router.delete("/{ticket_id}/messages/{message_id}", response_model=ApiResponse[None])
async def delete_ticket_message(
    request: Annotated[TicketMessageDeleteRequest, Depends()],
    actor: RequiredActor,
    handler: DeleteTicketMessageDI,
) -> ApiResponse[None]:
    command: DeleteTicketMessageCommand = request.to_command(actor=actor)
    result: Result[None] = await handler.execute(command)
    return match_result(result)


@router.get("/{ticket_id}", response_model=ApiResponse[TicketDetailView])
async def get_ticket(
    request: Annotated[TicketDetailRequest, Depends()],
    actor: RequiredActor,
    handler: GetTicketDetailDI,
) -> ApiResponse[TicketDetailView]:
    query: GetTicketDetailQuery = request.to_query(actor=actor)
    detail: TicketDetail = unwrap_result(await handler.execute(query))
    return ApiResponse(data=detail.view, meta=_page_meta(detail.messages_page_info))


def _page_meta(page_info: PageInfo) -> dict[str, object]:
    return {
        "next_cursor": page_info.next_cursor,
        "prev_cursor": page_info.prev_cursor,
        "has_more": page_info.has_more,
        "has_prev": page_info.has_prev,
    }
