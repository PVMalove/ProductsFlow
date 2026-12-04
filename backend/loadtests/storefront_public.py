"""Run a paced public Storefront smoke test against an existing test stack."""

import argparse
import asyncio
from collections import Counter, defaultdict
from math import ceil
from time import perf_counter

import httpx

THRESHOLDS_MS = {"catalog": (100, 200), "search": (150, 300)}


async def run(base_url: str, rate: int, duration: int, query: str) -> bool:
    latencies: dict[str, list[float]] = defaultdict(list)
    errors: Counter[str] = Counter()
    pool = httpx.Limits(max_connections=30, max_keepalive_connections=20)
    async with httpx.AsyncClient(
        base_url=base_url, timeout=3, limits=pool, trust_env=False
    ) as client:

        async def request(index: int, *, count: bool = True) -> None:
            route = "catalog" if index % 13 < 9 else "search"
            channel = "web" if index % 2 else "ios"
            path = f"/api/{channel}/v1/catalog"
            params: dict[str, str | int] = {"limit": 20}
            if route == "search":
                params["q"] = query
            started = perf_counter()
            try:
                response = await client.get(
                    path + ("/products" if route == "catalog" else "/search"),
                    params=params,
                )
                if response.status_code != 200 or not response.headers.get(
                    "x-request-id"
                ):
                    errors[f"{route}:{response.status_code}"] += 1
            except httpx.HTTPError as error:
                errors[f"{route}:{type(error).__name__}"] += 1
            finally:
                if count:
                    latencies[route].append((perf_counter() - started) * 1000)

        for index in (0, 9, 1, 10):
            await request(index, count=False)
        if errors:
            print(f"Warmup failed: {dict(errors)}")
            return False
        started = perf_counter()
        async with asyncio.TaskGroup() as tasks:
            for index in range(rate * duration):
                await asyncio.sleep(max(0, started + index / rate - perf_counter()))
                tasks.create_task(request(index))

    passed = not errors
    for route, (target_p95, target_p99) in THRESHOLDS_MS.items():
        samples = sorted(latencies[route])
        if not samples:
            passed = False
            continue
        p95 = samples[ceil(len(samples) * 0.95) - 1]
        p99 = samples[ceil(len(samples) * 0.99) - 1]
        print(f"{route}: requests={len(samples)} p95={p95:.1f} ms p99={p99:.1f} ms")
        passed &= p95 < target_p95 and p99 < target_p99
    print(f"Requests: {sum(map(len, latencies.values()))}, errors: {dict(errors)}")
    return passed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8088")
    parser.add_argument("--rate", type=int, default=30)
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--query", default="товар")
    args = parser.parse_args()
    if args.rate < 1 or args.seconds < 1 or args.rate * args.seconds < 13:
        parser.error("Provide at least thirteen requests across both routes")
    raise SystemExit(
        0 if asyncio.run(run(args.base_url, args.rate, args.seconds, args.query)) else 1
    )


if __name__ == "__main__":
    main()
