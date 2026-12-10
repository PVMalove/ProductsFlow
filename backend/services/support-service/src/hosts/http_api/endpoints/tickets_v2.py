from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Response
from kernel_platform.http.match import unwrap_result
from kernel_platform.security import Actor

from contracts.ticket import TicketDetailView, TicketView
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
from core.application.views import ticket_view
from core.container import Container
from core.domain.repositories import PageInfo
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


def build_router(actor_dependency: Callable[..., Awaitable[Actor]]) -> APIRouter:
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
    @inject
    async def create_ticket(
        request: TicketCreateRequest,
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            CreateTicketCommandHandler, Depends(Provide[Container.create_ticket])
        ],
        response: Response,
    ) -> TicketDetailView:
        ticket = unwrap_result(await handler.execute(request.to_command(actor=actor)))
        response.headers["Location"] = f"/api/v2/tickets/{ticket.id}"
        return ticket

    @router.get("")
    @inject
    async def list_tickets(
        request: Annotated[TicketListRequest, Depends()],
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            ListTicketsQueryHandler, Depends(Provide[Container.list_tickets])
        ],
    ) -> Tickets:
        page = await handler.execute(request.to_query(actor=actor))
        return Tickets([ticket_view(ticket) for ticket in page.items], page.page_info)

    @router.get("/admin")
    @inject
    async def list_admin_tickets(
        request: Annotated[AdminTicketListRequest, Depends()],
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            ListAdminTicketsQueryHandler, Depends(Provide[Container.list_admin_tickets])
        ],
    ) -> Tickets:
        page = unwrap_result(await handler.execute(request.to_query(actor=actor)))
        return Tickets([ticket_view(ticket) for ticket in page.items], page.page_info)

    @router.get("/admin/{ticket_id}")
    @inject
    async def admin_ticket(
        request: Annotated[AdminTicketDetailRequest, Depends()],
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            GetTicketDetailQueryHandler, Depends(Provide[Container.get_ticket])
        ],
    ) -> TicketHistory:
        detail = unwrap_result(await handler.execute(request.to_query(actor=actor)))
        return TicketHistory(detail.view, detail.messages_page_info)

    @router.get("/{ticket_id}")
    @inject
    async def ticket(
        request: Annotated[TicketDetailRequest, Depends()],
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            GetTicketDetailQueryHandler, Depends(Provide[Container.get_ticket])
        ],
    ) -> TicketHistory:
        detail = unwrap_result(await handler.execute(request.to_query(actor=actor)))
        return TicketHistory(detail.view, detail.messages_page_info)

    @router.post("/{ticket_id}/messages", status_code=201)
    @inject
    async def add_message(
        ticket_id: UUID,
        request: TicketMessageCreateRequest,
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            AddTicketMessageCommandHandler, Depends(Provide[Container.add_message])
        ],
    ) -> TicketView:
        return unwrap_result(
            await handler.execute(request.to_command(ticket_id=ticket_id, actor=actor))
        )

    @router.patch("/{ticket_id}/status")
    @inject
    async def change_status(
        ticket_id: UUID,
        request: TicketStatusChangeRequest,
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            ChangeTicketStatusCommandHandler, Depends(Provide[Container.change_status])
        ],
    ) -> TicketView:
        return unwrap_result(
            await handler.execute(request.to_command(ticket_id=ticket_id, actor=actor))
        )

    @router.patch("/{ticket_id}/messages/{message_id}")
    @inject
    async def edit_message(
        ticket_id: UUID,
        message_id: UUID,
        request: TicketMessageEditRequest,
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            EditTicketMessageCommandHandler, Depends(Provide[Container.edit_message])
        ],
    ) -> TicketView:
        return unwrap_result(
            await handler.execute(
                request.to_command(
                    ticket_id=ticket_id, message_id=message_id, actor=actor
                )
            )
        )

    @router.delete("/{ticket_id}/messages/{message_id}", status_code=204)
    @inject
    async def delete_message(
        request: Annotated[TicketMessageDeleteRequest, Depends()],
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            DeleteTicketMessageCommandHandler,
            Depends(Provide[Container.delete_message]),
        ],
    ) -> None:
        unwrap_result(await handler.execute(request.to_command(actor=actor)))

    return router
