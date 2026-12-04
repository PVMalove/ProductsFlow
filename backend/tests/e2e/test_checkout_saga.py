import asyncio
import uuid

import httpx

from .conftest import login_seeded_admin, register_and_login


async def _seed_cart(
    gateway_client: httpx.AsyncClient,
) -> tuple[dict[str, str], dict[str, str]]:
    suffix = uuid.uuid4().hex
    buyer_token = await register_and_login(
        gateway_client, email=f"buyer-{suffix}@example.test"
    )
    buyer = {"Authorization": f"Bearer {buyer_token}"}
    admin_token = await login_seeded_admin(gateway_client)
    admin = {"Authorization": f"Bearer {admin_token}"}

    product = await gateway_client.post(
        "/api/v1/products",
        headers=admin,
        json={
            "name": f"Checkout product {suffix}",
            "description": "Product for the checkout saga",
            "price": 19.99,
            "category": "E2E",
        },
    )
    assert product.status_code == 201, product.text
    product_id = product.json()["data"]["id"]

    # Catalog creates the stock projection asynchronously.
    async with asyncio.timeout(30):
        while True:
            adjustment = await gateway_client.post(
                f"/api/v1/inventory/{product_id}/adjustments",
                headers=admin,
                json={"delta": 2, "reason": "E2E checkout"},
            )
            if adjustment.status_code == 200:
                break
            assert adjustment.status_code == 404, adjustment.text
            assert adjustment.json()["error"]["code"] == "inventory_not_found"
            await asyncio.sleep(0.6)

    line = await gateway_client.post(
        "/api/v1/cart/lines",
        headers=buyer,
        json={"product_id": product_id, "quantity": 2},
    )
    assert line.status_code == 201, line.text

    return buyer, admin


async def test_checkout_reaches_completed_and_keeps_order_private(
    gateway_client: httpx.AsyncClient,
) -> None:
    buyer, admin = await _seed_cart(gateway_client)
    suffix = uuid.uuid4().hex
    checkout = await gateway_client.post(
        "/api/v1/checkout", headers={**buyer, "Idempotency-Key": suffix}
    )
    assert checkout.status_code == 201, checkout.text
    order = checkout.json()["data"]
    assert order["status"] == "pending"
    assert order["lines"][0]["unit_price_kopecks"] == 1999
    order_url = f"/api/v1/orders/{order['id']}"

    foreign_order = await gateway_client.get(order_url, headers=admin)
    assert foreign_order.status_code == 404, foreign_order.text
    assert foreign_order.json()["error"]["code"] == "order_not_found"

    async with asyncio.timeout(30):
        while True:
            response = await gateway_client.get(order_url, headers=buyer)
            assert response.status_code == 200, response.text
            order = response.json()["data"]
            if order["status"] == "completed":
                break
            assert order["status"] == "pending", order
            await asyncio.sleep(0.6)

    assert "saga_step" not in order
    cart = await gateway_client.get("/api/v1/cart", headers=buyer)
    assert cart.status_code == 200, cart.text
    assert cart.json()["data"]["lines"] == []


async def test_confirmed_checkout_recovers_failed_payment_result(
    gateway_client: httpx.AsyncClient,
) -> None:
    buyer, admin = await _seed_cart(gateway_client)
    cart = await gateway_client.get("/api/v2/cart", headers=buyer)
    assert cart.status_code == 200
    version = cart.json()["cart_version"]
    quote = await gateway_client.get(
        "/api/v2/orders/checkout-quote",
        params={"cart_version": version},
        headers=buyer,
    )
    assert quote.status_code == 200
    assert quote.json()["total"] == {"amount_minor": 3998, "currency": "RUB"}

    idempotency_key = str(uuid.uuid4())
    headers = {**buyer, "Idempotency-Key": idempotency_key}
    payload = {
        "cart_version": version,
        "expected_total": quote.json()["total"],
        "payment_method_token": "decline",
    }
    checkout = await gateway_client.post(
        "/api/v2/orders", headers=headers, json=payload
    )
    assert checkout.status_code == 201, checkout.text
    order = checkout.json()
    assert checkout.headers["location"] == f"/api/v2/orders/{order['id']}"

    recovery_url = "/api/v2/orders/checkout-result"
    async with asyncio.timeout(30):
        while True:
            result = await gateway_client.get(recovery_url, headers=headers)
            assert result.status_code == 200, result.text
            assert result.json()["id"] == order["id"]
            if result.json()["status"] == "failed":
                assert result.json()["failure_reason"] == "PAYMENT_DECLINED"
                break
            assert result.json()["status"] == "pending", result.text
            await asyncio.sleep(0.6)

    replayed = await gateway_client.post(
        "/api/v2/orders", headers=headers, json=payload
    )
    assert replayed.status_code == 200
    assert replayed.json()["id"] == order["id"]
    foreign = await gateway_client.get(
        recovery_url, headers={**admin, "Idempotency-Key": idempotency_key}
    )
    assert foreign.status_code == 404
