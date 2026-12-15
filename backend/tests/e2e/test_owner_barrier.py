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
    profile = await gateway_client.get("/api/v1/users/me", headers=owner)
    assert profile.status_code == 200, profile.text
    owner_id = profile.json()["data"]["id"]
    product = {
        "name": f"Barrier product {uuid4().hex}",
        "description": "Barrier",
        "price": 10,
        "category": "E2E",
    }
    created = await gateway_client.post("/api/v2/products", headers=owner, json=product)
    assert created.status_code == 201, created.text

    admin_token = await login_seeded_admin(gateway_client)
    admin = {"Authorization": f"Bearer {admin_token}"}
    accepted = await gateway_client.patch(
        f"/api/v2/users/{owner_id}/deactivate", headers=admin
    )
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["status"] == "pending"
    async with asyncio.timeout(30):
        while True:
            status = await gateway_client.get(
                accepted.headers["location"], headers=admin
            )
            assert status.status_code == 200, status.text
            if status.json()["status"] == "completed":
                break
            assert status.json()["status"] == "pending", status.text
            await asyncio.sleep(0.6)

    # Gateway shares a 2 requests/s write quota across the whole E2E suite.
    # Retry only an explicit refusal before the request reaches Catalog.
    for attempt in range(4):
        rejected = await gateway_client.post(
            "/api/v2/products", headers=owner, json=product
        )
        if rejected.status_code != 429 or attempt == 3:
            break
        await asyncio.sleep(0.6)
    assert rejected.status_code == 403, rejected.text
    hidden = await gateway_client.get(created.headers["location"])
    assert hidden.status_code == 404, hidden.text
