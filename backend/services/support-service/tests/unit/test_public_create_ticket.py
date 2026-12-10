import uuid
from collections.abc import Callable

from dependency_injector import providers
from fastapi.testclient import TestClient
from kernel_domain.result import Result
from kernel_platform.security import Actor, ActorRole

from contracts.ticket import TicketDetailView
from core.application.commands import CreateTicketCommand
from core.application.views import ticket_detail_view
from core.container import Container
from core.domain.entities.ticket import Ticket
from hosts.http_api.main import create_app


def test_create_ticket_requires_authentication() -> None:
    with TestClient(create_app()) as client:
        response = client.post(
            "/api/v1/tickets",
            json={"subject": "Subject", "first_message": "Message"},
        )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


def test_create_ticket_rejects_invalid_token() -> None:
    with TestClient(create_app()) as client:
        response = client.post(
            "/api/v1/tickets",
            headers={"Authorization": "Bearer definitely-invalid"},
            json={"subject": "Subject", "first_message": "Message"},
        )

    assert response.status_code == 401


def test_create_ticket_returns_created_resource(
    authenticated_graph: Callable[[Actor], Container],
) -> None:
    author_id = uuid.uuid4()

    class FakeHandler:
        async def execute(
            self, command: CreateTicketCommand
        ) -> Result[TicketDetailView]:
            ticket = Ticket.create(
                author_id=command.author_id,
                subject=command.subject,
                first_message=command.first_message,
            ).value
            return Result[TicketDetailView].ok(
                ticket_detail_view(ticket, ticket.messages)
            )

    graph = authenticated_graph(Actor(id=author_id, role=ActorRole.USER))
    graph.create_ticket.override(providers.Object(FakeHandler()))
    with TestClient(
        create_app(graph), headers={"Authorization": "Bearer fixture"}
    ) as client:
        response = client.post(
            "/api/v1/tickets",
            json={"subject": "  Subject  ", "first_message": "  Message  "},
        )

    assert response.status_code == 201
    body = response.json()["data"]
    assert body["author_id"] == str(author_id)
    assert body["subject"] == "Subject"
    assert body["messages"][0]["body"] == "Message"
