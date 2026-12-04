import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path

import httpx
from kernel_platform.outbox.publisher import compute_backoff
from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from infrastructure.db.deactivation import acknowledge_keycloak
from infrastructure.db.engine import build_engine
from infrastructure.db.entity_configurations.models import (
    HistoricalReconciliationModel,
    KeycloakProfileLinkModel,
    KeycloakSyncJobModel,
)
from infrastructure.db.historical_reconciliation import finish_historical_reconciliation
from infrastructure.keycloak.admin import KeycloakAdmin, KeycloakSyncError
from settings import settings

logger = logging.getLogger(__name__)


async def synchronize_one(
    sessions: async_sessionmaker[AsyncSession], admin: KeycloakAdmin
) -> bool:
    historical = exists().where(
        HistoricalReconciliationModel.user_id == KeycloakSyncJobModel.user_id,
        HistoricalReconciliationModel.completed_at.is_(None),
    )
    async with sessions.begin() as session:
        entry = (
            await session.execute(
                select(KeycloakSyncJobModel, KeycloakProfileLinkModel)
                .join(KeycloakProfileLinkModel)
                .where(
                    KeycloakSyncJobModel.completed_at.is_(None),
                    KeycloakSyncJobModel.next_attempt_at <= func.now(),
                )
                .order_by(
                    historical,
                    KeycloakSyncJobModel.next_attempt_at,
                    KeycloakSyncJobModel.user_id,
                )
                .limit(1)
                .with_for_update(of=KeycloakSyncJobModel, skip_locked=True)
            )
        ).one_or_none()
        if entry is None:
            return False
        job, link = entry
        try:
            async with asyncio.timeout(25):
                await admin.reconcile(
                    issuer=link.issuer,
                    subject=link.subject,
                    user_id=link.user_id,
                    enabled=job.desired_enabled,
                    revoke=job.revoke_pending,
                )
        except (TimeoutError, KeycloakSyncError) as error:
            job.attempts += 1
            job.next_attempt_at = datetime.now(UTC) + compute_backoff(job.attempts)
            job.last_failure = (
                error.code if isinstance(error, KeycloakSyncError) else "timeout"
            )
            logger.warning("Keycloak lifecycle retry scheduled (%s)", job.last_failure)
        else:
            job.completed_at = datetime.now(UTC)
            job.revoke_pending = False
            job.last_failure = None
            if not job.desired_enabled:
                await acknowledge_keycloak(session, link.user_id)
                await finish_historical_reconciliation(session, link.user_id, "revoked")
        return True


async def main() -> None:
    key_file = settings.identity_keycloak_admin_secret_file
    if not key_file:
        raise RuntimeError("Identity Keycloak worker requires a client secret file")
    engine = build_engine(settings.identity_database_url)
    try:
        async with httpx.AsyncClient(timeout=4) as http:
            admin = KeycloakAdmin(
                http,
                issuer=settings.identity_profile_keycloak_issuer,
                client=settings.identity_keycloak_admin_client,
                secret=Path(key_file).read_text().strip(),
                production=settings.app_env.lower() in {"prod", "production"},
            )
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            while True:
                if not await synchronize_one(sessions, admin):
                    await asyncio.sleep(1)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
