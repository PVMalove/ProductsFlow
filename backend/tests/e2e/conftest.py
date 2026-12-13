import asyncio
import base64
import logging
import os
import socket
import subprocess
import time
import uuid
from collections.abc import AsyncIterator, Iterable
from pathlib import Path
from random import uniform
from secrets import token_bytes, token_urlsafe
from tempfile import TemporaryDirectory

import httpx
import pytest
import pytest_asyncio

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_COMPOSE_FILES = (
    "docker-compose.yml",
    "docker-compose.e2e.yml",
)
_COMPOSE_PROJECT = f"productsflow-e2e-{uuid.uuid4().hex[:12]}"
_ADMIN_EMAIL = "e2e-admin@example.test"
_ADMIN_PASSWORD = "E2e-admin-password-123"
_logger = logging.getLogger(__name__)
_READINESS_DEADLINE_SECONDS = 30.0
_MIN_RETRY_DELAY_SECONDS = 0.1
_MAX_RETRY_DELAY_SECONDS = 2.0


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _compose_command(*args: str) -> list[str]:
    command = ["docker", "compose", "--project-name", _COMPOSE_PROJECT]
    for compose_file in _COMPOSE_FILES:
        command.extend(("--file", compose_file))
    return [*command, *args]


def _run_compose(*args: str, environment: dict[str, str]) -> None:
    result = subprocess.run(
        _compose_command(*args),
        cwd=_BACKEND_DIR,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(
            f"docker compose {' '.join(args)} failed with {result.returncode}:\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )


async def _log_catalog_failure(
    response: httpx.Response, *, environment: dict[str, str]
) -> None:
    if (
        response.status_code < 500
        or response.request.url.path != "/api/v1/products/search"
    ):
        return
    try:
        result = await asyncio.to_thread(
            subprocess.run,
            _compose_command("logs", "--no-color", "--tail", "100", "catalog-api"),
            cwd=_BACKEND_DIR,
            env=environment,
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
    except OSError, subprocess.TimeoutExpired:
        _logger.warning("Could not retrieve Catalog API failure details")
        return
    # Include exception types and summaries from the isolated test stack.
    # Exclude request headers, payloads, SQL parameters, and environment dumps.
    for line in result.stdout.splitlines():
        _, _, message = line.partition("|")
        message = message.strip()
        if message.startswith(("httpx.", "sqlalchemy.exc.", "redis.exceptions.")):
            _logger.error("Catalog API: %s", message[:400])
        elif message.startswith(
            ("ValueError:", "KeyError:", "TypeError:", "TimeoutError:")
        ):
            _logger.error("Catalog API: %s", message[:400])


async def _wait_for_response(
    client: httpx.AsyncClient,
    *,
    method: str,
    url: str,
    expected_status: int,
    retry_statuses: Iterable[int] = (),
    **request_kwargs: object,
) -> httpx.Response:
    """Опрашивает только явно транзиентные исходы; любой другой HTTP-отказ финален."""
    allowed_retries = frozenset(retry_statuses)
    deadline = time.monotonic() + _READINESS_DEADLINE_SECONDS
    delay = _MIN_RETRY_DELAY_SECONDS
    last_body = "<no response received>"

    while True:
        try:
            response = await client.request(method, url, **request_kwargs)
        except httpx.RequestError as error:
            last_body = f"<request error: {error}>"
        else:
            last_body = response.text
            if response.status_code == expected_status:
                return response
            if response.status_code not in allowed_retries:
                pytest.fail(
                    f"{method} {url} returned unexpected {response.status_code}: "
                    f"{last_body}"
                )

        if time.monotonic() >= deadline:
            pytest.fail(
                f"Timed out after {_READINESS_DEADLINE_SECONDS:.0f}s waiting for "
                f"{method} {url} to return {expected_status}; "
                f"last response body: {last_body}"
            )
        await asyncio.sleep(min(_MAX_RETRY_DELAY_SECONDS, delay * uniform(0.8, 1.2)))
        delay = min(_MAX_RETRY_DELAY_SECONDS, delay * 2)


async def wait_for_support_user(
    client: httpx.AsyncClient, *, headers: dict[str, str]
) -> None:
    """Ждёт, пока Support применит событие о пользователе из Identity."""
    await _wait_for_response(
        client,
        method="GET",
        url="/api/v1/tickets",
        expected_status=200,
        retry_statuses=(401,),
        headers=headers,
    )


async def wait_for_ticket_closed(
    client: httpx.AsyncClient, *, url: str, headers: dict[str, str]
) -> dict[str, object]:
    """Опрашивает ответ детали тикета, пока async-консьюмер удаления
    пользователя Support его не закроет. В отличие от `_wait_for_response`,
    транзиентный сигнал живёт в теле ответа, не в статус-коде: повторяется
    только `200` с нетерминальным `status` — любой другой исход (не-`200`
    или ошибка запроса) немедленно завершает тест."""
    deadline = time.monotonic() + _READINESS_DEADLINE_SECONDS
    delay = _MIN_RETRY_DELAY_SECONDS
    last_body = "<no response received>"

    while True:
        response = await client.get(url, headers=headers)
        last_body = response.text
        if response.status_code != 200:
            pytest.fail(
                f"GET {url} returned unexpected {response.status_code}: {last_body}"
            )
        data = response.json()["data"]
        if data["status"] == "CLOSED":
            return data

        if time.monotonic() >= deadline:
            pytest.fail(
                f"Timed out after {_READINESS_DEADLINE_SECONDS:.0f}s waiting for "
                f"{url} to close; last response body: {last_body}"
            )
        await asyncio.sleep(min(_MAX_RETRY_DELAY_SECONDS, delay * uniform(0.8, 1.2)))
        delay = min(_MAX_RETRY_DELAY_SECONDS, delay * 2)


async def login_seeded_admin(client: httpx.AsyncClient) -> str:
    response = await client.post(
        "/api/v1/auth/login",
        data={"username": _ADMIN_EMAIL, "password": _ADMIN_PASSWORD},
    )
    if response.status_code != 200:
        pytest.fail(
            f"Seeded E2E admin login failed: {response.status_code}: {response.text}"
        )
    return str(response.json()["access_token"])


async def register_and_login(client: httpx.AsyncClient, *, email: str) -> str:
    """Создаёт E2E-пользователя через identity и возвращает его JWT."""
    password = "E2e-only-password-123"
    registration = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password},
    )
    assert registration.status_code == 201, registration.text

    login = await client.post(
        "/api/v1/auth/login",
        data={"username": email, "password": password},
    )
    assert login.status_code == 200, login.text
    return str(login.json()["access_token"])


@pytest.fixture(scope="session")
def storefront_port() -> int:
    return _free_tcp_port()


@pytest_asyncio.fixture(scope="session")
async def gateway_client(storefront_port: int) -> AsyncIterator[httpx.AsyncClient]:
    port = _free_tcp_port()
    profiles = [
        name for name in os.environ.get("COMPOSE_PROFILES", "").split(",") if name
    ]
    with TemporaryDirectory(prefix="productsflow-storefront-") as credential_dir:
        (Path(credential_dir) / "token").write_text(token_urlsafe(32), encoding="ascii")
        barrier_dir = Path(credential_dir) / "owner-barrier"
        barrier_dir.mkdir()
        (barrier_dir / "key").write_bytes(base64.b64encode(token_bytes(32)))
        environment = {
            **os.environ,
            "CATALOG_OWNER_BARRIER_KEY_FILE": "/run/owner-barrier/key",
            "CATALOG_OWNER_BARRIER_KEY_DIR": str(barrier_dir),
            "IDENTITY_OWNER_BARRIER_KEY_FILE": "/run/owner-barrier/key",
            "IDENTITY_OWNER_BARRIER_KEY_DIR": str(barrier_dir),
            "COMPOSE_PROFILES": ",".join(
                dict.fromkeys([*profiles, "grpc", "storefront"])
            ),
            "E2E_GATEWAY_PORT": str(port),
            "STOREFRONT_PORT": str(storefront_port),
            "CATALOG_GRPC_READ_DIR": credential_dir,
            "CATALOG_GRPC_READ_TOKEN_FILE": "/run/catalog-grpc-read/token",
        }

        try:
            _run_compose("up", "--build", "--detach", "--wait", environment=environment)

            async def log_catalog_failure(response: httpx.Response) -> None:
                await _log_catalog_failure(response, environment=environment)

            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}",
                event_hooks={"response": [log_catalog_failure]},
                timeout=15.0,
                limits=httpx.Limits(max_keepalive_connections=0),
            ) as client:
                await _wait_for_response(
                    client,
                    method="GET",
                    url="/.well-known/jwks.json",
                    expected_status=200,
                )
                admin_token = await login_seeded_admin(client)
                await wait_for_support_user(
                    client, headers={"Authorization": f"Bearer {admin_token}"}
                )
                yield client
        finally:
            _run_compose("down", "-v", "--remove-orphans", environment=environment)


@pytest_asyncio.fixture(scope="session")
async def storefront_client(
    gateway_client: httpx.AsyncClient, storefront_port: int
) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{storefront_port}",
        timeout=15.0,
        limits=httpx.Limits(max_keepalive_connections=0),
    ) as client:
        await _wait_for_response(
            client, method="GET", url="/health/live", expected_status=200
        )
        yield client
