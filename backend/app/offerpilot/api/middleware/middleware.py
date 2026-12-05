"""FastAPI middleware for OfferPilot security and safe observability."""

import logging
import re
import secrets
import time
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.offerpilot.config.settings import get_settings

logger = logging.getLogger(__name__)
CallNext = Callable[[Request], Awaitable[Response]]
_SAFE_REQUEST_ID = re.compile(r"[0-9a-f]{24}\Z")


def _api_error(
    request: Request,
    status: int,
    code: str,
    message: str,
) -> JSONResponse:
    request.state.error_code = code
    response = JSONResponse(
        status_code=status,
        content={
            "error": {
                "code": code,
                "message": message,
                "retryable": False,
            }
        },
    )
    response.headers["Cache-Control"] = "no-store"
    return response


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Add X-Request-ID to all requests and responses."""

    async def dispatch(self, request: Request, call_next: CallNext) -> Response:
        supplied = request.headers.get("X-Request-ID", "")
        request_id = supplied if _SAFE_REQUEST_ID.fullmatch(supplied) else secrets.token_hex(12)
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add non-content-reflecting browser security headers to all responses."""

    async def dispatch(self, request: Request, call_next: CallNext) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response


class OriginPolicyMiddleware(BaseHTTPMiddleware):
    """Reject requests whose Origin is outside the configured allowlist."""

    def __init__(self, app, allowed_origins: list[str]) -> None:
        super().__init__(app)
        self.allowed_origins = frozenset(origin.strip() for origin in allowed_origins if origin.strip())

    async def dispatch(self, request: Request, call_next: CallNext) -> Response:
        origin = request.headers.get("Origin")
        if origin and origin not in self.allowed_origins:
            return _api_error(
                request,
                403,
                "origin_not_allowed",
                "Origin is not allowed",
            )
        return await call_next(request)


class AuthMiddleware(BaseHTTPMiddleware):
    """Validate protected routes with constant-time Bearer comparison."""

    async def dispatch(self, request: Request, call_next: CallNext) -> Response:
        settings = get_settings()
        if not settings.offerpilot_require_auth or request.url.path.startswith("/health"):
            return await call_next(request)
        if request.url.path in {"/docs", "/redoc", "/openapi.json"}:
            return await call_next(request)

        expected = settings.offerpilot_api_key.strip()
        if not expected:
            return _api_error(
                request,
                401,
                "unauthorized",
                "Server authentication is not configured",
            )

        scheme, separator, token = request.headers.get("Authorization", "").partition(" ")
        provided = token.strip() if separator and scheme.lower() == "bearer" else ""
        if not provided or not secrets.compare_digest(provided, expected):
            response = _api_error(request, 401, "unauthorized", "Unauthorized")
            response.headers["WWW-Authenticate"] = "Bearer"
            return response
        return await call_next(request)


class LoggingMiddleware(BaseHTTPMiddleware):
    """Emit one structured, payload-free record for every HTTP request."""

    async def dispatch(self, request: Request, call_next: CallNext) -> Response:
        started = time.monotonic()
        response = await call_next(request)
        duration_ms = int((time.monotonic() - started) * 1000)
        error_code = getattr(request.state, "error_code", "")
        if not error_code and response.status_code >= 400:
            error_code = f"http_{response.status_code}"
        logger.info(
            "OfferPilot HTTP request",
            extra={
                "request_id": getattr(request.state, "request_id", "unknown"),
                "http_method": request.method,
                "http_path": request.url.path,
                "http_status": response.status_code,
                "duration_ms": duration_ms,
                "error_code": error_code,
            },
        )
        return response
