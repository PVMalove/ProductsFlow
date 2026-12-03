# ruff: noqa: E501
"""Команда и handler создания авторизации платежа (issue #368)."""

import logging
from dataclasses import dataclass

from kernel_domain.result import Result

from contracts.payment import PaymentAuthorizationView
from core.application.caller import PaymentCaller, owner_id_for
from core.application.views import payment_authorization_view
from core.domain.entities.payment_authorization import PaymentAuthorization
from core.domain.errors import PaymentErrors
from core.domain.psp_client import PspClient, UnknownPspScenarioTokenError
from core.domain.unit_of_work import PaymentUnitOfWork

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AuthorizePaymentCommand:
    """DTO для авторизации платежа, идемпотентной по `idempotency_key`."""

    actor: PaymentCaller
    idempotency_key: str
    amount: int
    payment_method_token: str


class AuthorizePaymentCommandHandler:
    """
    Business Logic Summary

    Context & Purpose: Идемпотентная авторизация платежа через детерминированный Test PSP.
    Validations: Сумма должна быть положительной (PaymentAuthorization.create); тот же idempotency_key с другим amount/payment_method_token — конфликт.
    Side Effects: Повторный вызов с тем же ключом и телом не переспрашивает PSP и не создаёт новую строку.
    """

    def __init__(self, uow: PaymentUnitOfWork, psp_client: PspClient) -> None:
        self._uow = uow
        self._psp_client = psp_client

    async def execute(
        self, command: AuthorizePaymentCommand
    ) -> Result[PaymentAuthorizationView]:
        owner_id = owner_id_for(command.actor)
        async with self._uow:
            existing = await self._uow.payments.get_by_authorization_key(
                command.idempotency_key
            )
            if existing is not None:
                return self._reuse_authorization(existing, command)

            try:
                outcome = await self._psp_client.authorize(
                    command.payment_method_token, command.amount
                )
            except UnknownPspScenarioTokenError:
                return Result[PaymentAuthorizationView].fail(
                    PaymentErrors.unknown_test_scenario_token()
                )

            result = PaymentAuthorization.create(
                command.idempotency_key,
                command.amount,
                command.payment_method_token,
                outcome,
                owner_id=owner_id,
            )
            if result.is_err:
                return Result[PaymentAuthorizationView].fail(result.error)

            payment = result.value
            if not await self._uow.payments.add(payment):
                existing = await self._uow.payments.get_by_authorization_key(
                    command.idempotency_key
                )
                if existing is None:
                    return Result[PaymentAuthorizationView].fail(
                        PaymentErrors.idempotency_conflict()
                    )
                return self._reuse_authorization(existing, command)
            await self._uow.commit()

        logger.info(
            "Авторизация создана: idempotency_key=%s status=%s actor=%s",
            command.idempotency_key,
            payment.status,
            command.actor.id,
        )
        return Result[PaymentAuthorizationView].ok(payment_authorization_view(payment))

    @staticmethod
    def _reuse_authorization(
        payment: PaymentAuthorization, command: AuthorizePaymentCommand
    ) -> Result[PaymentAuthorizationView]:
        if (
            payment.owner_id != owner_id_for(command.actor)
            or payment.amount != command.amount
            or payment.payment_method_token != command.payment_method_token
        ):
            return Result[PaymentAuthorizationView].fail(
                PaymentErrors.idempotency_conflict()
            )
        return Result[PaymentAuthorizationView].ok(payment_authorization_view(payment))
