from datetime import UTC, datetime

from persistence_postgres.outbox.models import Base
from sqlalchemy import BigInteger, DateTime, func
from sqlalchemy.orm import Mapped, mapped_column


class ProcessedMessage(Base):
    """Inbox-таблица, используемая inventory-worker для at-least-once
    доставки Product-lifecycle событий (зеркалит catalog/support-worker,
    issue #367)."""

    __tablename__ = "processed_messages"

    message_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(UTC),
    )
