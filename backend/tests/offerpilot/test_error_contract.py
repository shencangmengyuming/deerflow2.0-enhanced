"""Public OfferPilot error envelope and bounded request parsing contracts."""

import asyncio
import json
import logging
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request
from pydantic import BaseModel
from starlette.background import BackgroundTask
from starlette.responses import Response, StreamingResponse
from uvicorn.protocols.http.h11_impl import RequestResponseCycle


def run_at_uvicorn_boundary(app, path):
    """Use Uvicorn's real exception/logging wrapper with an in-memory transport."""
    messages = []
    connection_closed = []
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    cycle = SimpleNamespace(
        scope=scope,
        logger=logging.getLogger("uvicorn.error"),
        response_started=False,
        response_complete=False,
        disconnected=False,
        transport=SimpleNamespace(close=lambda: connection_closed.append(True)),
    )

    async def receive():
        await asyncio.Event().wait()

    async def send(message):
        messages.append(message)
        if message["type"] == "http.response.start":
            assert not cycle.response_started, "attempted a second response"
            cycle.response_started = True
        elif message["type"] == "http.response.body" and not message.get("more_body", False):
            cycle.response_complete = True

    cycle.receive = receive
    cycle.send = send
    asyncio.run(RequestResponseCycle.run_asgi(cycle, app))
    return messages, connection_closed


def test_api_error_is_not_wrapped_in_detail(offerpilot_client):
    from app.offerpilot.api.dependencies import OfferPilotServices

    offerpilot_client.app.state.offerpilot_services = OfferPilotServices(settings=offerpilot_client.app.state.settings, resume_diagnostician=object())
    response = offerpilot_client.post("/api/resume/diagnose", json={"content": ""})
    assert response.status_code == 400
    assert response.json() == {
        "error": {
            "code": "validation_error",
            "message": "resume content is required",
            "retryable": False,
            "field": "content",
        }
    }
    assert response.headers["Cache-Control"] == "no-store"


def test_invalid_json_has_go_compatible_shape(offerpilot_client):
    from app.offerpilot.api.dependencies import OfferPilotServices

    offerpilot_client.app.state.offerpilot_services = OfferPilotServices(settings=offerpilot_client.app.state.settings, matcher=object())
    response = offerpilot_client.post(
        "/api/match",
        content=b"{",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json() == {
        "error": {
            "code": "invalid_json",
            "message": "Invalid JSON",
            "retryable": False,
        }
    }
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("field", [None, "content"])
def test_explicit_api_error_preserves_status_retryability_and_optional_field(offerpilot_client, field):
    @offerpilot_client.app.get("/test/api-error")
    async def fail():
        from app.offerpilot.api.errors import APIError

        raise APIError("provider_unavailable", "Try again later", 503, True, field)

    response = offerpilot_client.get("/test/api-error")
    assert response.status_code == 503
    expected = {"code": "provider_unavailable", "message": "Try again later", "retryable": True}
    if field is not None:
        expected["field"] = field
    assert response.json() == {"error": expected}
    assert response.headers["Cache-Control"] == "no-store"


def test_request_validation_does_not_expose_input(offerpilot_client):
    class Input(BaseModel):
        count: int

    @offerpilot_client.app.post("/test/validated")
    async def validated(body: Input):
        return body.model_dump()

    response = offerpilot_client.post("/test/validated", json={"count": "private resume text"})
    assert response.status_code == 400
    assert response.json() == {"error": {"code": "invalid_json", "message": "Invalid JSON", "retryable": False}}
    assert response.headers["Cache-Control"] == "no-store"


def test_unhandled_failure_has_safe_go_compatible_error(offerpilot_client, caplog, capsys):
    @offerpilot_client.app.get("/test/unhandled")
    async def fail():
        raise RuntimeError("credential and resume contents must stay private")

    response = offerpilot_client.get("/test/unhandled")
    assert response.status_code == 500
    assert response.json() == {"error": {"code": "internal", "message": "Internal server error", "retryable": True}}
    assert response.headers["Cache-Control"] == "no-store"
    assert "credential and resume contents" not in caplog.text
    assert "credential and resume contents" not in capsys.readouterr().out


def test_unhandled_failure_stays_private_at_uvicorn_boundary(offerpilot_app, caplog):
    @offerpilot_app.get("/test/server-unhandled")
    async def fail():
        raise RuntimeError("private resume answer audio credential provider material")

    messages, closed = run_at_uvicorn_boundary(offerpilot_app, "/test/server-unhandled")
    starts = [message for message in messages if message["type"] == "http.response.start"]
    assert len(starts) == 1
    assert starts[0]["status"] == 500
    assert (b"cache-control", b"no-store") in starts[0]["headers"]
    assert json.loads(b"".join(message.get("body", b"") for message in messages)) == {"error": {"code": "internal", "message": "Internal server error", "retryable": True}}
    assert "private resume answer audio credential provider material" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)
    assert closed == []


def test_stream_failure_stays_private_and_never_starts_second_response(offerpilot_app, caplog):
    @offerpilot_app.get("/test/server-stream")
    async def stream():
        async def chunks():
            yield b"already started"
            raise RuntimeError("private streaming provider credential")

        return StreamingResponse(chunks())

    messages, closed = run_at_uvicorn_boundary(offerpilot_app, "/test/server-stream")
    assert [message["status"] for message in messages if message["type"] == "http.response.start"] == [200]
    assert b"".join(message.get("body", b"") for message in messages) == b"already started"
    assert "private streaming provider credential" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)
    # Existing BaseHTTPMiddleware completes its stream before propagating the
    # source error. Recovery must preserve the messages it already sent.
    assert closed == []


def test_recovery_leaves_an_unfinished_asgi_stream_for_server_to_close(caplog):
    from app.offerpilot.api.errors import PrivacyRecoveryMiddleware

    async def partial_stream(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"partial", "more_body": True})
        raise RuntimeError("private unfinished stream credential")

    messages, closed = run_at_uvicorn_boundary(PrivacyRecoveryMiddleware(partial_stream), "/test/partial")
    assert dict(messages[0]["headers"])[b"cache-control"] == b"no-store"
    assert messages == [
        {"type": "http.response.start", "status": 200, "headers": messages[0]["headers"]},
        {"type": "http.response.body", "body": b"partial", "more_body": True},
    ]
    assert closed == [True]
    assert "private unfinished stream credential" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


def test_background_failure_preserves_completed_response_without_private_log(offerpilot_app, caplog):
    async def background():
        raise RuntimeError("private background resume credential")

    @offerpilot_app.get("/test/server-background")
    async def completed():
        return Response(b"complete", background=BackgroundTask(background))

    messages, closed = run_at_uvicorn_boundary(offerpilot_app, "/test/server-background")
    assert [message["status"] for message in messages if message["type"] == "http.response.start"] == [200]
    assert b"".join(message.get("body", b"") for message in messages) == b"complete"
    assert "private background resume credential" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)
    assert closed == []


def test_structured_http_error_keeps_headers_and_fields(offerpilot_client):
    @offerpilot_client.app.get("/test/http-error")
    async def fail():
        raise HTTPException(
            status_code=409,
            detail={"error": {"code": "conflict", "message": "Already running", "retryable": True}},
            headers={"Retry-After": "5"},
        )

    response = offerpilot_client.get("/test/http-error")
    assert response.status_code == 409
    assert response.json() == {"error": {"code": "conflict", "message": "Already running", "retryable": True}}
    assert response.headers["Retry-After"] == "5"
    assert response.headers["Cache-Control"] == "no-store"


def test_legacy_internal_error_scrubs_message_and_overrides_cache_headers(offerpilot_client):
    @offerpilot_client.app.get("/test/legacy-internal")
    async def fail():
        raise HTTPException(
            status_code=500,
            detail={"error": {"code": "internal", "message": "private provider credential"}},
            headers={"cache-control": "public, max-age=3600"},
        )

    response = offerpilot_client.get("/test/legacy-internal")
    assert response.status_code == 500
    assert response.json() == {"error": {"code": "internal", "message": "Internal server error", "retryable": True}}
    assert response.headers.get_list("Cache-Control") == ["no-store"]


@pytest.fixture
def strict_json_endpoint(offerpilot_app):
    @offerpilot_app.post("/test/strict-json")
    async def parse(request: Request):
        from app.offerpilot.api.errors import StrictRequestModel, read_json

        class Input(StrictRequestModel):
            content: str

        body = await read_json(request, Input, 32)
        return body.model_dump()


@pytest.mark.parametrize(
    "body",
    [
        b'{"content":"ok","unknown":true}',
        b'{"content":123}',
        b'{"content":"ok"} {}',
        b"{",
        b"",
        b"[]",
        b'{"content":"\xff"}',
    ],
)
def test_strict_parser_rejects_malformed_or_unknown_data(offerpilot_client, strict_json_endpoint, body):
    response = offerpilot_client.post("/test/strict-json", content=body)
    assert response.status_code == 400
    assert response.json() == {"error": {"code": "invalid_json", "message": "Invalid JSON", "retryable": False}}
    assert response.headers["Cache-Control"] == "no-store"


def test_strict_parser_accepts_valid_json_at_exact_byte_limit(offerpilot_client, strict_json_endpoint):
    response = offerpilot_client.post("/test/strict-json", content=b'{"content":"012345678901234567"}')
    assert response.status_code == 200
    assert response.json() == {"content": "012345678901234567"}


@pytest.mark.parametrize("headers", [{}, {"Content-Length": "1"}])
def test_strict_parser_limits_bytes_before_decoding(offerpilot_client, strict_json_endpoint, headers):
    # Oversized malformed JSON must produce 413, even when Content-Length lies.
    response = offerpilot_client.post("/test/strict-json", content=b"{" * 33, headers=headers)
    assert response.status_code == 413
    assert response.json() == {"error": {"code": "body_too_large", "message": "request body exceeds 32 bytes", "retryable": False}}
    assert response.headers["Cache-Control"] == "no-store"


def test_body_reader_rejects_declared_oversize_without_consuming_stream():
    from app.offerpilot.api.errors import APIError, read_body

    async def receive():
        pytest.fail("a declared oversized request must not be consumed")

    request = Request({"type": "http", "headers": [(b"content-length", b"33")]}, receive)
    with pytest.raises(APIError) as failure:
        asyncio.run(read_body(request, 32))
    assert failure.value.status_code == 413
    assert failure.value.payload() == {"error": {"code": "body_too_large", "message": "request body exceeds 32 bytes", "retryable": False}}


def test_body_reader_stops_chunked_stream_when_limit_is_exceeded():
    from app.offerpilot.api.errors import APIError, read_body

    chunks = iter([b"{" * 16, b"{" * 17])

    async def receive():
        chunk = next(chunks, None)
        if chunk is None:
            pytest.fail("body reader continued after exceeding its limit")
        return {"type": "http.request", "body": chunk, "more_body": True}

    request = Request({"type": "http", "headers": []}, receive)
    with pytest.raises(APIError) as failure:
        asyncio.run(read_body(request, 32))
    assert failure.value.status_code == 413
    assert failure.value.code == "body_too_large"


def test_body_reader_counts_utf8_bytes_instead_of_characters():
    from app.offerpilot.api.errors import APIError, read_body

    async def receive():
        return {"type": "http.request", "body": "简历".encode(), "more_body": False}

    request = Request({"type": "http", "headers": []}, receive)
    with pytest.raises(APIError) as failure:
        asyncio.run(read_body(request, 5))
    assert failure.value.status_code == 413
