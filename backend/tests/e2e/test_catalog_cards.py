import httpx


async def test_card_routes_reach_catalog(gateway_client: httpx.AsyncClient) -> None:
    root = "/api/v1/catalog/cards"
    headers = {
        "Origin": "http://localhost:3000",
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "X-Catalog-Tenant, If-None-Match",
    }
    preflight = await gateway_client.options(root, headers=headers)
    assert preflight.status_code == 204
    allowed = preflight.headers["access-control-allow-headers"].lower()
    assert "x-catalog-tenant" in allowed and "if-none-match" in allowed
    # Validation precedes database access even without a seeded card projection.
    for path in (f"{root}?after=broken", f"{root}/bad-id"):
        response = await gateway_client.get(path)
        assert response.status_code == 422, response.text
