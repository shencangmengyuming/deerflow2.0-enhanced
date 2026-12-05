"""Stable OfferPilot API errors and compatibility exception handlers."""

import logging
import re
import secrets
import time

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.offerpilot.api.middleware.middleware import log_request

logger = logging.getLogger(__name__)
_SAFE_REQUEST_ID = re.compile(r"[0-9a-f]{24}\Z")


class APIError(Exception):
    """An intentional public error with a Go-compatible response envelope."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int,
        retryable: bool,
        field: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable
        self.field = field

    def payload(self) -> dict[str, object]:
        error: dict[str, object] = {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.field:
            error["field"] = self.field
        return {"error": error}


class StrictRequestModel(BaseModel):
    """Base for JSON request schemas that reject unknown fields and coercion."""

    model_config = ConfigDict(extra="forbid", strict=True)


async def read_body(request: Request, limit: int) -> bytes:
    """Bound the received bytes before parsing, including untrusted length headers."""
    content_length = request.headers.get("content-length")
    if content_length is not None and int(content_length) > limit:
        raise APIError("body_too_large", f"request body exceeds {limit} bytes", 413, False)

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise APIError("body_too_large", f"request body exceeds {limit} bytes", 413, False)
        body.extend(chunk)
    return bytes(body)


async def read_json[RequestModel: StrictRequestModel](request: Request, model: type[RequestModel], limit: int) -> RequestModel:
    """Decode exactly one bounded JSON value into a strict request schema."""
    body = await read_body(request, limit)
    try:
        return model.model_validate_json(body)
    except ValidationError:
        raise APIError("invalid_json", "Invalid JSON", 400, False) from None


def _error_response(error: APIError, headers: dict[str, str] | None = None) -> JSONResponse:
    response = JSONResponse(
        status_code=error.status_code,
        content=error.payload(),
        headers=headers,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


class PrivacyRecoveryMiddleware:
    """Recover HTTP failures before Starlette can expose them to server logging."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False
        started = time.monotonic()
        state = scope.setdefault("state", {})
        supplied = dict(scope.get("headers", [])).get(b"x-request-id", b"").decode("latin1")
        state["request_id"] = supplied if _SAFE_REQUEST_ID.fullmatch(supplied) else secrets.token_hex(12)
        status = 500

        async def track_response(message: Message) -> None:
            nonlocal response_started, status
            if message["type"] == "http.response.start":
                # Once headers are attempted, a second response is unsafe even if
                # the transport's send operation raises.
                response_started = True
                status = message["status"]
                headers = {key.lower(): value for key, value in message.get("headers", [])}
                headers.update({b"x-request-id": state["request_id"].encode(), b"x-content-type-options": b"nosniff", b"referrer-policy": b"no-referrer", b"cache-control": b"no-store"})
                message["headers"] = list(headers.items())
            await send(message)

        try:
            await self.app(scope, receive, track_response)
        except Exception:
            state["error_code"] = "internal"
            # Never include the exception, traceback, URL, headers, or body here.
            logger.error("Unhandled OfferPilot HTTP failure (response_started=%s)", response_started)
            if not response_started:
                response = _error_response(APIError("internal", "Internal server error", 500, True))
                try:
                    await response(scope, receive, track_response)
                except Exception:
                    logger.error("OfferPilot HTTP recovery response could not be sent")
            # After a partial response, return without completing it. The ASGI
            # server closes the incomplete connection using safe protocol metadata.
        finally:
            log_request(scope, status, started)


def install_exception_handlers(app: FastAPI) -> None:
    """Install the public error contract without exposing request or provider data."""

    @app.exception_handler(APIError)
    async def api_error_handler(request: Request, error: APIError) -> JSONResponse:
        request.state.error_code = error.code
        return _error_response(error)

    @app.exception_handler(RequestValidationError)
    async def request_validation_handler(request: Request, error: RequestValidationError) -> JSONResponse:
        # Go's strict decoder treats malformed JSON and schema mismatches alike.
        request.state.error_code = "invalid_json"
        return _error_response(APIError("invalid_json", "Invalid JSON", 400, False))

    @app.exception_handler(HTTPException)
    async def legacy_http_error_handler(request: Request, error: HTTPException) -> Response:
        detail = error.detail
        structured = detail.get("error") if isinstance(detail, dict) else None
        if not isinstance(structured, dict) or not {"code", "message"} <= structured.keys():
            response = await http_exception_handler(request, error)
            response.headers["Cache-Control"] = "no-store"
            return response

        code = structured["code"]
        message = structured["message"]
        field = structured.get("field")
        if code == "validation":
            code = "validation_error"
        elif code == "internal":
            message = "Internal server error"
        request.state.error_code = code

        return _error_response(
            APIError(code, message, error.status_code, structured.get("retryable", error.status_code >= 500), field),
            error.headers,
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, error: Exception) -> JSONResponse:
        request.state.error_code = "internal"
        return _error_response(APIError("internal", "Internal server error", 500, True))
