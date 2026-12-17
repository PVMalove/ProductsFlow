# ruff: noqa: E501
import logging
import time
import uuid
from contextvars import Token
from typing import Any, Protocol

from opentelemetry import trace
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from observability.context import (
    actor_id_var,
    request_id_var,
    span_id_var,
    trace_id_var,
)

logger = logging.getLogger(__name__)

_METRICS_ENDPOINT = "/metrics"


class TokenVerifier(Protocol):
    """Форма, совместимая с `IdentityClient.verify_token` (identity передаёт
    локальный verifier, catalog/support — `IdentityClient`, )."""

    async def verify_token(self, token: str) -> dict[str, Any]:
        """Валидирует JWT-токен и извлекает пэйлоад.

        Ожидается, что реализация сходит в кеш/сеть за JWKS, проверит подпись, срок жизни (exp) и аудиторию (aud).

        Args:
            token (str): Сырой Bearer-токен без префикса.

        Returns:
            dict[str, Any]: Декодированный пэйлоад токена.

        Raises:
            Exception: При любой проблеме с валидацией (протух, подпись кривая, сеть отвалилась)."""
        ...


class RequestContextMiddleware:
    """Единая точка, где `request_id`/`actor_id` попадают в контекст запроса
    и в одну access-log-строку на запрос . Middleware не знает,
    какой `TokenVerifier` ему подсунули."""

    def __init__(self, app: ASGIApp, verifier: TokenVerifier | None = None) -> None:
        """Сетапит мидлварь.

        Args:
            app (ASGIApp): Next ASGI-апп (FastAPI/Starlette).
            verifier (TokenVerifier): Зависимость для валидации токена. Может быть локальным jwt-декодером или gRPC/HTTP клиентом в identity."""
        self.app = app
        self._verifier = verifier

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Keep context through the last streamed chunk without buffering the body."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive)
        request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        request.state.request_id = request_id
        request_id_reset = request_id_var.set(request_id)
        # Trace context first: _set_actor_id can itself log (e.g. a bearer
        # token that fails verification) — if that ran before trace/span
        # were bound, that one log line would show trace_id/span_id as null
        # while every other line for the same request has them.
        trace_id_reset, span_id_reset = self._set_trace_context()
        actor_id_reset = None
        started_at = time.perf_counter()
        status_code = 500

        async def send_with_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            actor_id_reset = await self._set_actor_id(request)
            await self.app(scope, receive, send_with_id)
        finally:
            duration_ms = (time.perf_counter() - started_at) * 1000
            # Prometheus polls /metrics every scrape_interval (prometheus.yml)
            # — logging that on every scrape is pure noise, not application
            # activity, and floods Loki (same reasoning as /metrics being
            # excluded from HTTP metrics and traces elsewhere).
            if request.url.path != _METRICS_ENDPOINT:
                # x_user_id/x_user_role — сырые значения хэдеров как они дошли до
                # сервиса (в норме — пустые: gateway их зануляет, ADR 0005/issue
                # #286). Единственный способ автоматически подтвердить это
                # anti-spoofing поведение по issue #292 — их непустое значение
                # здесь сигнализирует о попытке подделки или об обходе gateway.
                logger.info(
                    "%s %s request_id=%s x_user_id=%r x_user_role=%r",
                    request.method,
                    request.url.path,
                    request_id,
                    request.headers.get("x-user-id", ""),
                    request.headers.get("x-user-role", ""),
                    extra={
                        "method": request.method,
                        "path": request.url.path,
                        "status_code": status_code,
                        "duration_ms": duration_ms,
                    },
                )
            request_id_var.reset(request_id_reset)
            if actor_id_reset is not None:
                actor_id_var.reset(actor_id_reset)
            if trace_id_reset is not None:
                trace_id_var.reset(trace_id_reset)
            if span_id_reset is not None:
                span_id_var.reset(span_id_reset)

    async def _set_actor_id(self, request: Request) -> Token[int | str | None] | None:
        """Хелпер. Выковыривает токен, валидирует через `verifier` и сетит `actor_id_var`.

        Проглатывает любые эксепшены при валидации, чтобы не ронять запрос — аутентификация это забота эндпоинтов, мидлварь работает по best effort.

        Args:
            request (Request): Реквест.

        Returns:
            Token[int | str | None] | None: Токен contextvar для последующего отката, или None если нет хидера/упала валидация."""
        if self._verifier is None:
            return None

        auth_header = request.headers.get("authorization", "")
        if not auth_header.lower().startswith("bearer "):
            return None
        try:
            payload = await self._verifier.verify_token(auth_header[7:])
            sub = payload.get("sub")
            if sub is None:
                return None
            try:
                actor_id: int | str = int(sub)
            except TypeError, ValueError:
                actor_id = str(sub)
            return actor_id_var.set(actor_id)
        except Exception:
            logger.warning("Не удалось верифицировать bearer-токен", exc_info=True)
            return None

    @staticmethod
    def _set_trace_context() -> tuple[
        Token[str | None] | None, Token[str | None] | None
    ]:
        span = trace.get_current_span()
        span_context = span.get_span_context()
        if not span_context.is_valid:
            return None, None
        return (
            trace_id_var.set(trace.format_trace_id(span_context.trace_id)),
            span_id_var.set(trace.format_span_id(span_context.span_id)),
        )
