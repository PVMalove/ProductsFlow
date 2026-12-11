from collections.abc import Callable
from dataclasses import dataclass
from ipaddress import ip_address, ip_network

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette_compress import DEFAULT_CONTENT_TYPES, CompressMiddleware

from observability.rate_limit import RateLimitMiddleware, RateLimits, RatePolicy

_TRUSTED_NETWORKS = (
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "127.0.0.0/8",
    "::1/128",
)


@dataclass(frozen=True)
class WebHardeningOptions:
    enable_compression: bool = True
    enable_rate_limiting: bool = True
    enable_forwarded_headers: bool = True
    forward_limit: int = 1
    trusted_proxy_networks: tuple[str, ...] = _TRUSTED_NETWORKS
    rate_limits: RateLimits | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.forward_limit <= 10:
            raise ValueError("The forwarded header limit must be between 1 and 10")


class _ForwardedHeadersMiddleware:
    def __init__(
        self, app: ASGIApp, networks: tuple[str, ...], forward_limit: int
    ) -> None:
        self._app = app
        self._networks = tuple(ip_network(network) for network in networks)
        self._limit = forward_limit

    def _trusted(self, host: str) -> bool:
        try:
            address = ip_address(host)
        except ValueError:
            return False
        return any(address in network for network in self._networks)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and (client := scope.get("client")):
            if self._trusted(client[0]):
                scope = self._forward(scope, client[0])
        await self._app(scope, receive, send)

    def _forward(self, scope: Scope, peer: str) -> Scope:
        headers = Headers(scope=scope)
        chain = [
            value.strip()
            for header in headers.getlist("x-forwarded-for")
            for value in header.split(",")
        ]
        schemes = [
            value.strip().lower()
            for header in headers.getlist("x-forwarded-proto")
            for value in header.split(",")
        ]
        forwarded = dict(scope)
        for depth, hop in enumerate(reversed(chain[-self._limit :])):
            if not self._trusted(peer):
                break
            try:
                peer = str(ip_address(hop))
            except ValueError:
                break
            forwarded["client"] = (peer, 0)
            self._set_scheme(forwarded, schemes, depth)
        if not chain:
            self._set_scheme(forwarded, schemes, 0)
        return forwarded

    @staticmethod
    def _set_scheme(scope: Scope, schemes: list[str], depth: int) -> None:
        if depth < len(schemes) and schemes[-1 - depth] in {"http", "https"}:
            scope["scheme"] = schemes[-1 - depth]


def harden_web_app(
    app: ASGIApp,
    options: WebHardeningOptions = WebHardeningOptions(),
    *,
    select_policy: Callable[[Scope], RatePolicy | None] = lambda scope: None,
) -> ASGIApp:
    if options.enable_rate_limiting:
        app = RateLimitMiddleware(
            app, limits=options.rate_limits, select_policy=select_policy
        )
    if options.enable_compression:
        app = CompressMiddleware(
            app,
            minimum_size=0,
            zstd=False,
            brotli_quality=1,
            gzip_level=1,
            content_types=DEFAULT_CONTENT_TYPES
            | {"application/problem+json", "application/manifest+json"},
            streaming_content_types=(),
        )
    if options.enable_forwarded_headers:
        app = _ForwardedHeadersMiddleware(
            app, options.trusted_proxy_networks, options.forward_limit
        )
    return app
