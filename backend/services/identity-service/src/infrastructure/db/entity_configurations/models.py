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

from contracts.keycloak_reconciliation import ReconciliationOutcome


class UserModel(Base):
    """Представление персистентности агрегата User доменной модели identity."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "pending_reactivation_id IS NULL OR (NOT is_active AND NOT is_deleted)",
            name="ck_users_pending_reactivation_inactive",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true"
    )
    is_deleted: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    pending_reactivation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class KeycloakProfileLinkModel(Base):
    __tablename__ = "keycloak_profile_links"
    __table_args__ = (
        UniqueConstraint("issuer", "subject", name="uq_keycloak_profile_links_subject"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    issuer: Mapped[str] = mapped_column(Text)
    subject: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))


class KeycloakSyncJobModel(Base):
    __tablename__ = "keycloak_sync_jobs"
    __table_args__ = (
        Index(
            "ix_keycloak_sync_jobs_due",
            "next_attempt_at",
            postgresql_where=text("completed_at IS NULL"),
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("keycloak_profile_links.user_id", ondelete="CASCADE"),
        primary_key=True,
    )
    desired_enabled: Mapped[bool] = mapped_column(Boolean)
    revoke_pending: Mapped[bool] = mapped_column(Boolean)
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_failure: Mapped[str | None] = mapped_column(Text)


class DeactivationOperationModel(Base):
    __tablename__ = "deactivation_operations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    identity_version: Mapped[int] = mapped_column(BigInteger)
    catalog_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    keycloak_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReactivationOperationModel(Base):
    __tablename__ = "identity_reactivation_operations"
    __table_args__ = (
        Index(
            "uq_identity_pending_reactivation",
            "user_id",
            unique=True,
            postgresql_where=text("completed_at IS NULL"),
        ),
        Index(
            "ix_identity_reactivation_due",
            "next_attempt_at",
            "id",
            postgresql_where=text("completed_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    lease_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    keycloak_failure: Mapped[str | None] = mapped_column(Text)
    keycloak_enabled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class HistoricalReconciliationModel(Base):
    __tablename__ = "keycloak_historical_reconciliations"
    __table_args__ = (
        CheckConstraint(
            "(completed_at IS NULL AND outcome IS NULL) OR "
            "(completed_at IS NOT NULL AND outcome IS NOT NULL "
            "AND outcome IN ('revoked', 'superseded'))",
            name="ck_historical_reconciliation_outcome",
        ),
        Index(
            "uq_pending_historical_reconciliation",
            "user_id",
            unique=True,
            postgresql_where=text("completed_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[ReconciliationOutcome | None] = mapped_column(Text)
