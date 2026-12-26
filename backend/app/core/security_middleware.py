"""HTTP perimeter security headers, request-size limits, and strict CORS parsing."""

from fastapi import status
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response


def parse_cors_origins(raw_origins: str | None) -> list[str]:
    """Parse explicit comma-separated CORS origins; rejects wildcards (`*`)."""
    if not raw_origins:
        return []
    origins: list[str] = []
    for part in raw_origins.split(","):
        cleaned = part.strip().rstrip("/")
        if not cleaned:
            continue
        if cleaned == "*" or "*" in cleaned:
            raise ValueError("Wildcard CORS origins are forbidden")
        if not cleaned.startswith(("https://", "http://")):
            raise ValueError("CORS origins must use explicit http:// or https:// scheme")
        if cleaned not in origins:
            origins.append(cleaned)
    return origins


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach hardened security response headers across all FastAPI responses."""

    def __init__(self, app, *, enable_hsts: bool = False) -> None:
        super().__init__(app)
        self._enable_hsts = enable_hsts

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
        )
        response.headers.setdefault(
            "Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"
        )
        path = request.url.path
        if path.startswith(("/api/auth", "/api/conversations", "/api/customer", "/api/automation")):
            response.headers.setdefault("Cache-Control", "no-store")
            response.headers.setdefault("Pragma", "no-cache")
        if self._enable_hsts:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response


class RequestSizeLimitMiddleware(BaseHTTPMiddleware):
    """Reject oversized request bodies before JSON parsing (including chunked requests)."""

    def __init__(
        self,
        app,
        *,
        default_max_bytes: int = 65_536,
        customer_max_bytes: int = 16_384,
    ) -> None:
        super().__init__(app)
        self._default_max_bytes = default_max_bytes
        self._customer_max_bytes = customer_max_bytes

    async def dispatch(self, request: Request, call_next) -> Response:
        if request.method in ("POST", "PUT", "PATCH"):
            limit = (
                self._customer_max_bytes
                if request.url.path.startswith("/api/customer")
                else self._default_max_bytes
            )
            cl_header = request.headers.get("content-length")
            if cl_header is not None:
                try:
                    cl_value = int(cl_header.strip())
                except ValueError:
                    return JSONResponse(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        content={"detail": "Invalid Content-Length header"},
                    )
                if cl_value < 0 or cl_value > limit:
                    return JSONResponse(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        content={"detail": "Request payload exceeds allowed size limit"},
                    )

            # Guard against missing/spoofed Content-Length via chunked transfer
            raw_body = await request.body()
            if len(raw_body) > limit:
                return JSONResponse(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    content={"detail": "Request payload exceeds allowed size limit"},
                )

        return await call_next(request)
