import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, status
from kernel_domain.result import Result
from kernel_platform.http.envelope import ApiResponse
from kernel_platform.http.match import match_created, match_result, unwrap_result
from kernel_platform.security import Actor

from contracts.ticket import TicketDetailView, TicketView
from core.application.commands import (
    AddTicketMessageCommand,
    AddTicketMessageCommandHandler,
    ChangeTicketStatusCommand,
    ChangeTicketStatusCommandHandler,
    CreateTicketCommand,
    CreateTicketCommandHandler,
    DeleteTicketMessageCommand,
    DeleteTicketMessageCommandHandler,
    EditTicketMessageCommand,
    EditTicketMessageCommandHandler,
)
from core.application.queries import (
    GetTicketDetailQuery,
    GetTicketDetailQueryHandler,
    ListAdminTicketsQuery,
    ListAdminTicketsQueryHandler,
    ListTicketsQuery,
    ListTicketsQueryHandler,
    TicketDetail,
)
from core.application.views import ticket_view
from core.container import Container
from core.domain.repositories import PageInfo, TicketPage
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


def build_router(actor_dependency: Callable[..., Awaitable[Actor]]) -> APIRouter:
    router = APIRouter(prefix="/api/v1/tickets", tags=["tickets"])

    @router.post(
        "",
        response_model=ApiResponse[TicketDetailView],
        status_code=status.HTTP_201_CREATED,
    )
    @inject
    async def create_ticket(
        request: TicketCreateRequest,
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            CreateTicketCommandHandler, Depends(Provide[Container.create_ticket])
        ],
    ) -> ApiResponse[TicketDetailView]:
        command: CreateTicketCommand = request.to_command(actor=actor)
        result: Result[TicketDetailView] = await handler.execute(command)
        return match_created(result)

    @router.get("", response_model=ApiResponse[list[TicketView]])
    @inject
    async def list_tickets(
        request: Annotated[TicketListRequest, Depends()],
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            ListTicketsQueryHandler, Depends(Provide[Container.list_tickets])
        ],
    ) -> ApiResponse[list[TicketView]]:
        query: ListTicketsQuery = request.to_query(actor=actor)
        page: TicketPage = await handler.execute(query)
        return ApiResponse(
            data=[ticket_view(ticket) for ticket in page.items],
            meta=_page_meta(page.page_info),
        )

    @router.get("/admin", response_model=ApiResponse[list[TicketView]])
    @inject
    async def list_admin_tickets(
        request: Annotated[AdminTicketListRequest, Depends()],
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            ListAdminTicketsQueryHandler, Depends(Provide[Container.list_admin_tickets])
        ],
    ) -> ApiResponse[list[TicketView]]:
        query: ListAdminTicketsQuery = request.to_query(actor=actor)
        page: TicketPage = unwrap_result(await handler.execute(query))
        return ApiResponse(
            data=[ticket_view(ticket) for ticket in page.items],
            meta=_page_meta(page.page_info),
        )

    @router.get("/admin/{ticket_id}", response_model=ApiResponse[TicketDetailView])
    @inject
    async def get_admin_ticket_detail(
        request: Annotated[AdminTicketDetailRequest, Depends()],
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            GetTicketDetailQueryHandler, Depends(Provide[Container.get_ticket])
        ],
    ) -> ApiResponse[TicketDetailView]:
        query: GetTicketDetailQuery = request.to_query(actor=actor)
        detail: TicketDetail = unwrap_result(await handler.execute(query))
        return ApiResponse(data=detail.view, meta=_page_meta(detail.messages_page_info))

    @router.post(
        "/{ticket_id}/messages",
        response_model=ApiResponse[TicketView],
        status_code=status.HTTP_201_CREATED,
    )
    @inject
    async def add_ticket_message(
        ticket_id: uuid.UUID,
        request: TicketMessageCreateRequest,
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            AddTicketMessageCommandHandler, Depends(Provide[Container.add_message])
        ],
    ) -> ApiResponse[TicketView]:
        command: AddTicketMessageCommand = request.to_command(
            ticket_id=ticket_id, actor=actor
        )
        result: Result[TicketView] = await handler.execute(command)
        return match_created(result)

    @router.patch("/{ticket_id}/status", response_model=ApiResponse[TicketView])
    @inject
    async def change_ticket_status(
        ticket_id: uuid.UUID,
        request: TicketStatusChangeRequest,
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            ChangeTicketStatusCommandHandler, Depends(Provide[Container.change_status])
        ],
    ) -> ApiResponse[TicketView]:
        command: ChangeTicketStatusCommand = request.to_command(
            ticket_id=ticket_id, actor=actor
        )
        result: Result[TicketView] = await handler.execute(command)
        return match_result(result)

    @router.patch(
        "/{ticket_id}/messages/{message_id}", response_model=ApiResponse[TicketView]
    )
    @inject
    async def edit_ticket_message(
        ticket_id: uuid.UUID,
        message_id: uuid.UUID,
        request: TicketMessageEditRequest,
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            EditTicketMessageCommandHandler, Depends(Provide[Container.edit_message])
        ],
    ) -> ApiResponse[TicketView]:
        command: EditTicketMessageCommand = request.to_command(
            ticket_id=ticket_id, message_id=message_id, actor=actor
        )
        result: Result[TicketView] = await handler.execute(command)
        return match_result(result)

    @router.delete(
        "/{ticket_id}/messages/{message_id}", response_model=ApiResponse[None]
    )
    @inject
    async def delete_ticket_message(
        request: Annotated[TicketMessageDeleteRequest, Depends()],
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            DeleteTicketMessageCommandHandler,
            Depends(Provide[Container.delete_message]),
        ],
    ) -> ApiResponse[None]:
        command: DeleteTicketMessageCommand = request.to_command(actor=actor)
        result: Result[None] = await handler.execute(command)
        return match_result(result)

    @router.get("/{ticket_id}", response_model=ApiResponse[TicketDetailView])
    @inject
    async def get_ticket(
        request: Annotated[TicketDetailRequest, Depends()],
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            GetTicketDetailQueryHandler, Depends(Provide[Container.get_ticket])
        ],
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

    return router
