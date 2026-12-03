"""Преобразует платёжный агрегат в публичное представление."""

from contracts.payment import PaymentAuthorizationView
from core.domain.entities.payment_authorization import PaymentAuthorization


def payment_authorization_view(
    payment: PaymentAuthorization,
) -> PaymentAuthorizationView:
    return PaymentAuthorizationView(
        id=payment.id,
        idempotency_key=payment.idempotency_key,
        amount=payment.amount,
        payment_method_token=payment.payment_method_token,
        status=payment.status.value,
    )
