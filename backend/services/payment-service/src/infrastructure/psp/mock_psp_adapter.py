"""Deterministic PSP scenarios for development and test environments."""

from collections.abc import Mapping

from core.domain.psp_client import (
    PspAuthorizeOutcome,
    PspCaptureLookupOutcome,
    PspCaptureOutcome,
    PspClient,
    UnknownPspScenarioTokenError,
)

_AUTHORIZE_OUTCOMES: dict[str, PspAuthorizeOutcome] = {
    "success": PspAuthorizeOutcome.SUCCESS,
    "decline": PspAuthorizeOutcome.DECLINE,
    "timeout": PspAuthorizeOutcome.TIMEOUT,
    # Селектор для будущего capture-исхода — сама авторизация должна дойти до
    # AUTHORIZED, иначе `capture` для неё никогда не станет достижимым.
    "unknown_capture": PspAuthorizeOutcome.SUCCESS,
}

_CAPTURE_OUTCOMES: dict[str, PspCaptureOutcome] = {
    "success": PspCaptureOutcome.CAPTURED,
    "unknown_capture": PspCaptureOutcome.UNKNOWN,
}

# Issue #374 (бриф D3): в сценарии `unknown_capture` Test PSP операцию записал
# (ADR 0016: «сохраняет операцию по idempotency-ключу для сверки») — потерян
# только ответ, поэтому сверка находит capture. Ключ не участвует: исход
# по-прежнему выбирает только токен.
_CAPTURE_LOOKUP_OUTCOMES: dict[str, PspCaptureLookupOutcome] = {
    "success": PspCaptureLookupOutcome.CAPTURED,
    "unknown_capture": PspCaptureLookupOutcome.CAPTURED,
}


def _scenario[T](outcomes: Mapping[str, T], token: str) -> T:
    outcome = outcomes.get(token)
    if outcome is None:
        raise UnknownPspScenarioTokenError("Unknown test PSP scenario.")
    return outcome


class MockPspAdapter:
    """Реализация `domain.psp_client.PspClient`. Ни один метод не выполняет
    сетевых вызовов — исход определяется исключительно переданным токеном."""

    async def authorize(
        self, payment_method_token: str, amount: int
    ) -> PspAuthorizeOutcome:
        return _scenario(_AUTHORIZE_OUTCOMES, payment_method_token)

    async def capture(
        self, payment_method_token: str, idempotency_key: str
    ) -> PspCaptureOutcome:
        return _scenario(_CAPTURE_OUTCOMES, payment_method_token)

    async def lookup_capture(
        self, payment_method_token: str, idempotency_key: str
    ) -> PspCaptureLookupOutcome:
        return _scenario(_CAPTURE_LOOKUP_OUTCOMES, payment_method_token)


# Статическая структурная проверка (мирор inventory's repository-implementation
# assertion): mypy убеждается, что MockPspAdapter реализует весь PspClient-порт.
_mock_psp_adapter_implementation: type[PspClient] = MockPspAdapter
