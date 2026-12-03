from contracts.ticket import TicketDetailView, TicketMessageView, TicketView
from core.domain.entities.ticket import Ticket
from core.domain.entities.ticket_message import TicketMessage


def ticket_message_view(message: TicketMessage) -> TicketMessageView:
    return TicketMessageView(
        id=message.id,
        author_id=message.author_id,
        body=message.body,
        created_at=message.created_at,
        is_system=message.is_system,
        is_deleted=message.is_deleted,
    )


def ticket_view(ticket: Ticket) -> TicketView:
    return TicketView(
        id=ticket.id.value,
        author_id=ticket.author_id,
        subject=ticket.subject,
        status=ticket.status,
        created_at=ticket.created_at,
    )


def ticket_detail_view(
    ticket: Ticket, messages: list[TicketMessage]
) -> TicketDetailView:
    return TicketDetailView(
        id=ticket.id.value,
        author_id=ticket.author_id,
        subject=ticket.subject,
        status=ticket.status,
        created_at=ticket.created_at,
        messages=[ticket_message_view(message) for message in messages],
    )
