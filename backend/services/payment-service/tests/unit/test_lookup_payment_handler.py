"""application/queries/lookup_payment.py (issue #368, Seams for TDD #4) —
lookup по idempotency-ключу, единственный реалистичный сценарий reconciliation
(вызывающий может знать только ключ, который сам отправил)."""

import uuid

from kernel_platform.security import Actor, ActorRole

from core.application.queries import LookupPaymentQuery, LookupPaymentQueryHandler
from core.domain.entities.payment_authorization import PaymentAuthorization
from core.domain.psp_client import PspAuthorizeOutcome
from tests.unit.fake_payment_repository import FakePaymentAuthorizationRepository

ACTOR = Actor(id=uuid.uuid4(), role=ActorRole.USER)


def _authorized() -> PaymentAuthorization:
    return PaymentAuthorization.create(
        "auth-key-1", 1000, "success", PspAuthorizeOutcome.SUCCESS, owner_id=ACTOR.id
    ).value


async def test_lookup_by_authorize_key_returns_view() -> None:
    payment = _authorized()
    repo = FakePaymentAuthorizationRepository([payment])
    handler = LookupPaymentQueryHandler(repo)

    result = await handler.execute(
        LookupPaymentQuery(actor=ACTOR, idempotency_key="auth-key-1")
    )

    assert result.is_ok
    assert result.value.id == payment.id


async def test_lookup_by_void_key_returns_view() -> None:
    payment = _authorized()
    payment.void("void-key-1")
    repo = FakePaymentAuthorizationRepository([payment])
    handler = LookupPaymentQueryHandler(repo)

    result = await handler.execute(
        LookupPaymentQuery(actor=ACTOR, idempotency_key="void-key-1")
    )

    assert result.is_ok
    assert result.value.status == "voided"


async def test_lookup_unknown_key_fails() -> None:
    repo = FakePaymentAuthorizationRepository()
    handler = LookupPaymentQueryHandler(repo)

    result = await handler.execute(
        LookupPaymentQuery(actor=ACTOR, idempotency_key="missing")
    )

    assert result.is_err
    assert result.error.code == "authorization_not_found"
