import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path

from messaging_rabbitmq.outbox import compute_backoff
from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.container import Container, build_container, resolve, resources
from infrastructure.db.deactivation import acknowledge_keycloak
from infrastructure.db.entity_configurations.models import (
    HistoricalReconciliationModel,
    KeycloakProfileLinkModel,
    KeycloakSyncJobModel,
)
from infrastructure.db.historical_reconciliation import finish_historical_reconciliation
from infrastructure.db.reactivation import claim_reactivation, finish_reactivation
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


async def reactivate_one(
    sessions: async_sessionmaker[AsyncSession], admin: KeycloakAdmin
) -> bool:
    job = await claim_reactivation(sessions)
    if job is None:
        return False
    failure = None
    if job.issuer is None or job.subject is None:
        failure = "binding_missing"
    else:
        try:
            async with asyncio.timeout(25):
                await admin.reconcile(
                    issuer=job.issuer,
                    subject=job.subject,
                    user_id=job.user_id,
                    enabled=True,
                    revoke=False,
                )
        except (TimeoutError, KeycloakSyncError) as error:
            failure = error.code if isinstance(error, KeycloakSyncError) else "timeout"
    await finish_reactivation(sessions, job, failure)
    return True


async def main(container: Container | None = None) -> None:
    graph = container if container is not None else build_container(settings)
    key_file = graph.config.identity_keycloak_admin_secret_file()
    if not key_file:
        raise RuntimeError("Identity Keycloak worker requires a client secret file")
    async with resources(graph.engine, graph.sessionmaker, graph.keycloak_http):
        http = await resolve(graph.keycloak_http)
        admin = KeycloakAdmin(
            http,
            issuer=graph.config.identity_profile_keycloak_issuer(),
            client=graph.config.identity_keycloak_admin_client(),
            secret=Path(key_file).read_text().strip(),
            production=graph.config.app_env().lower() in {"prod", "production"},
        )
        sessions = await resolve(graph.sessionmaker)
        while True:
            synchronized = await synchronize_one(sessions, admin)
            reactivated = await reactivate_one(sessions, admin)
            if not synchronized and not reactivated:
                await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
