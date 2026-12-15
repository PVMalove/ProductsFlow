import asyncio
from uuid import uuid4

import httpx

from .conftest import login_seeded_admin, register_and_login


async def test_catalog_commits_the_owner_barrier_through_rabbitmq(
    gateway_client: httpx.AsyncClient,
) -> None:
    email = f"owner-barrier-{uuid4().hex}@example.test"
    token = await register_and_login(gateway_client, email=email)
    owner = {"Authorization": f"Bearer {token}"}
    profile = await _gateway_request(
        gateway_client, "GET", "/api/v1/users/me", headers=owner
    )
    assert profile.status_code == 200, profile.text
    owner_id = profile.json()["data"]["id"]
    product = {
        "name": f"Barrier product {uuid4().hex}",
        "description": "Barrier",
        "price": 10,
        "category": "E2E",
    }
    created = await _gateway_request(
        gateway_client, "POST", "/api/v2/products", headers=owner, json=product
    )
    assert created.status_code == 201, created.text

    admin_token = await login_seeded_admin(gateway_client)
    admin = {"Authorization": f"Bearer {admin_token}"}
    accepted = await _gateway_request(
        gateway_client, "PATCH", f"/api/v2/users/{owner_id}/deactivate", headers=admin
    )
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["status"] == "pending"
    async with asyncio.timeout(30):
        while True:
            status = await _gateway_request(
                gateway_client, "GET", accepted.headers["location"], headers=admin
            )
            assert status.status_code == 200, status.text
            if status.json()["status"] == "completed":
                break
            assert status.json()["status"] == "pending", status.text
            await asyncio.sleep(0.6)

    rejected = await _gateway_request(
        gateway_client, "POST", "/api/v2/products", headers=owner, json=product
    )
    assert rejected.status_code == 403, rejected.text
    hidden = await _gateway_request(gateway_client, "GET", created.headers["location"])
    assert hidden.status_code == 404, hidden.text


async def _gateway_request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    json: object = None,
) -> httpx.Response:
    # The gateway shares a 2 requests/s quota across v2 reads and writes.
    response = await client.request(method, url, headers=headers, json=json)
    for _ in range(3):
        if response.status_code != 429:
            break
        await asyncio.sleep(0.6)
        response = await client.request(method, url, headers=headers, json=json)
    return response
