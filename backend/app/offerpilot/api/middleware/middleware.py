"""FastAPI middleware for OfferPilot security and safe observability."""

import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.offerpilot.config.settings import get_settings

logger = logging.getLogger(__name__)
CallNext = Callable[[Request], Awaitable[Response]]


class SafeJSONFormatter(logging.Formatter):
    """Render the fixed request metadata without exception or arbitrary extras."""

    def format(self, record: logging.LogRecord) -> str:
        data = {"level": record.levelname, "event": record.getMessage()}
        for name in ("request_id", "http_method", "http_path", "http_status", "duration_ms", "error_code"):
            if hasattr(record, name):
                data[name] = getattr(record, name)
        return json.dumps(data, ensure_ascii=False)


def log_request(scope, status: int, started: float) -> None:
    state = scope.get("state", {})
    route = scope.get("route")
    logger.info(
        "OfferPilot HTTP request",
        extra={
            "request_id": state.get("request_id", "unknown"),
            "http_method": scope.get("method", "unknown"),
            "http_path": getattr(route, "path", "unmatched"),
            "http_status": status,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "error_code": state.get("error_code", "") or (f"http_{status}" if status >= 400 else ""),
        },
    )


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
        if request.method == "OPTIONS":
            response = Response(status_code=204)
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-File-Name, X-Request-ID"
            if origin:
                response.headers["Access-Control-Allow-Origin"] = origin
                response.headers["Vary"] = "Origin"
            return response
        return await call_next(request)


class AuthMiddleware(BaseHTTPMiddleware):
    """Validate protected routes with constant-time Bearer comparison."""

    async def dispatch(self, request: Request, call_next: CallNext) -> Response:
        settings = get_settings()
        expected = settings.offerpilot_api_key.strip()
        if request.url.path in {"/health", "/health/live", "/health/ready"}:
            return await call_next(request)
        if request.url.path in {"/docs", "/redoc", "/openapi.json"}:
            return await call_next(request)

        if not expected and not settings.offerpilot_require_auth:
            return await call_next(request)
        if not expected:
            return _api_error(
                request,
                401,
                "unauthorized",
                "Server authentication is not configured",
            )

        scheme, separator, token = request.headers.get("Authorization", "").partition(" ")
        provided = token.strip() if separator and scheme.lower() == "bearer" else ""
        if not provided or not secrets.compare_digest(provided.encode(), expected.encode()):
            response = _api_error(request, 401, "unauthorized", "Unauthorized")
            response.headers["WWW-Authenticate"] = "Bearer"
            return response
        return await call_next(request)
