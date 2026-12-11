from hashlib import sha256

from starlette.datastructures import Headers
from starlette.responses import Response


def compute_weak_etag(content: str | bytes) -> str:
    canonical = content.encode("utf-8") if isinstance(content, str) else content
    digest = sha256(canonical).hexdigest()[:16].upper()
    return f'W/"{digest}"'


def matches_if_none_match(headers: Headers, etag: str) -> bool:
    def normalise(tag: str) -> str:
        tag = tag.strip()
        return tag[2:].strip() if tag[:2].lower() == "w/" else tag

    target = normalise(etag)
    return bool(target) and any(
        normalise(candidate) in {target, "*"}
        for header in headers.getlist("if-none-match")
        for candidate in header.split(",")
    )


def apply_public_cache(
    request_headers: Headers,
    response: Response,
    *,
    etag: str,
    max_age_seconds: int,
    stale_while_revalidate_seconds: int,
    vary_by_authorization: bool = False,
) -> Response | None:
    if not etag.strip() or min(max_age_seconds, stale_while_revalidate_seconds) < 0:
        raise ValueError("An ETag and nonnegative cache durations are required")

    vary = (
        "Accept-Encoding, Authorization" if vary_by_authorization else "Accept-Encoding"
    )
    headers = {"Vary": vary}
    if vary_by_authorization and request_headers.get("authorization", "").strip():
        response.headers.update(headers)
        response.headers["Cache-Control"] = "private, no-store"
        if "etag" in response.headers:
            del response.headers["etag"]
        return None

    headers["Cache-Control"] = (
        f"public, max-age={max_age_seconds}, "
        f"stale-while-revalidate={stale_while_revalidate_seconds}"
    )
    headers["ETag"] = etag
    response.headers.update(headers)
    if matches_if_none_match(request_headers, etag):
        return Response(status_code=304, headers=headers)
    return None
