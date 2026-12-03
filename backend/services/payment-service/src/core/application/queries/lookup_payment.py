# ruff: noqa: E501
"""Query и handler поиска авторизации по idempotency-ключу (issue #368) —
единственный реалистичный сценарий reconciliation: вызывающий может знать
только ключ, который сам отправил (архитектурный бриф)."""

from dataclasses import dataclass

from kernel_domain.result import Result
from kernel_platform.security import Actor

from contracts.payment import PaymentAuthorizationView
from core.application.views import payment_authorization_view
from core.domain.errors import PaymentErrors
from core.domain.repositories import PaymentAuthorizationRepository


@dataclass(frozen=True)
class LookupPaymentQuery:
    idempotency_key: str
    actor: Actor


class LookupPaymentQueryHandler:
    """
    Business Logic Summary

    Context & Purpose: Поиск авторизации платежа по idempotency-ключу (authorize/void/capture).
    Validations: Чтение ограничено владельцем авторизации.
    Data Sourcing: PaymentAuthorizationRepository.get_owned_by_key.
    """

    def __init__(self, repository: PaymentAuthorizationRepository) -> None:
        self._repository = repository

    async def execute(
        self, query: LookupPaymentQuery
    ) -> Result[PaymentAuthorizationView]:
        payment = await self._repository.get_owned_by_key(
            query.idempotency_key, query.actor.id
        )
        if payment is None:
            return Result[PaymentAuthorizationView].fail(
                PaymentErrors.authorization_not_found()
            )
        return Result[PaymentAuthorizationView].ok(payment_authorization_view(payment))
