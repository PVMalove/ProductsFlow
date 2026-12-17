"""Preserve JSON money tokens across FastAPI's request and response boundaries."""

import json
from collections.abc import Callable, Coroutine
from decimal import Decimal
from typing import Any

import simplejson
from fastapi import Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute


class ProductRequest(Request):
    async def json(self) -> Any:
        return json.loads(await self.body(), parse_float=Decimal)


class ProductRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def route(request: Request) -> Response:
            return await handle(ProductRequest(request.scope, request.receive))

        return route


class ProductResponse(JSONResponse):
    def render(self, content: Any) -> bytes:
        # Pydantic serializes Decimal as text. Restore only product prices,
        # leaving identifiers, descriptions and cursor strings untouched.
        if isinstance(content, dict):
            data = content.get("data", content.get("items", content))
            for item in data if isinstance(data, list) else [data]:
                if isinstance(item, dict) and isinstance(item.get("price"), str):
                    item["price"] = Decimal(item["price"])
        return simplejson.dumps(
            content,
            use_decimal=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
