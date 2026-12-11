import uuid
from datetime import datetime

from persistence_postgres.outbox.models import Base
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column


class TicketModel(Base):
    __tablename__ = "tickets"
    __table_args__ = (
        Index("ix_tickets_author_created_at_id", "author_id", "created_at", "id"),
        CheckConstraint(
            "length(btrim(subject)) BETWEEN 1 AND 200", name="ck_tickets_subject_length"
        ),
        CheckConstraint(
            "status IN ('OPEN', 'IN_PROGRESS', 'RESOLVED', 'CLOSED')",
            name="ck_tickets_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default="OPEN"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class TicketMessageModel(Base):
    __tablename__ = "ticket_messages"
    __table_args__ = (
        Index(
            "ix_ticket_messages_ticket_created_at_id", "ticket_id", "created_at", "id"
        ),
        CheckConstraint(
            "length(btrim(body)) BETWEEN 1 AND 10000",
            name="ck_ticket_messages_body_length",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False
    )
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    is_system: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default="false"
    )
    is_deleted: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default="false"
    )


class ProcessedMessage(Base):
    """Inbox-квитанция для события identity, идентифицированного его outbox id."""

    __tablename__ = "processed_messages"

    message_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class TelegramGrantRow(Base):
    __tablename__ = "support_telegram_grants"

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TelegramLinkRow(Base):
    __tablename__ = "support_telegram_links"

    chat_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TelegramUpdateRow(Base):
    __tablename__ = "support_telegram_updates"
    __table_args__ = (
        Index(
            "ix_support_telegram_updates_pending",
            "chat_id",
            "update_id",
            postgresql_where=text("processed_at IS NULL"),
        ),
    )

    update_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    chat_id: Mapped[int] = mapped_column(BigInteger)
    voice_file_id: Mapped[str | None] = mapped_column(String(256))
    body: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IntakeRow(Base):
    __tablename__ = "support_intakes"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "request_key", name="uq_support_intakes_actor_request"
        ),
        Index(
            "ix_support_intakes_due",
            "next_attempt_at",
            postgresql_where=text("status IN ('queued', 'processing')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    request_key: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    fingerprint: Mapped[str] = mapped_column(String(64))
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text)
    is_voice: Mapped[bool] = mapped_column(Boolean)
    telegram_file_id: Mapped[str | None] = mapped_column(String(256))
    telegram_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20))
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    failure_code: Mapped[str | None] = mapped_column(String(40))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    lease: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    cleanup_pending: Mapped[bool] = mapped_column(Boolean, server_default="false")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class TelegramReceiptRow(Base):
    __tablename__ = "support_telegram_receipts"
    __table_args__ = (Index("ix_support_telegram_receipts_due", "available_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    lease: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
