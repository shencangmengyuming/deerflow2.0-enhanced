"""Security and privacy behavior at the complete OfferPilot ASGI boundary."""

import logging

from app.offerpilot.api import app as app_module


def test_bearer_auth_uses_compare_digest(offerpilot_client, monkeypatch):
    settings = offerpilot_client.app.state.settings
    settings.offerpilot_require_auth = True
    settings.offerpilot_api_key = "expected-secret"
    calls = []

    def compared(provided, expected):
        calls.append((provided, expected))
        return provided == expected

    monkeypatch.setattr("app.offerpilot.api.middleware.middleware.secrets.compare_digest", compared)
    response = offerpilot_client.get("/api/speech/providers", headers={"Authorization": "Bearer wrong-secret"})

    assert response.status_code == 401
    assert response.json() == {"error": {"code": "unauthorized", "message": "Unauthorized", "retryable": False}}
    assert calls == [(b"wrong-secret", b"expected-secret")]


def test_health_is_exempt_from_required_auth(offerpilot_client):
    offerpilot_client.app.state.settings.offerpilot_require_auth = True
    offerpilot_client.app.state.settings.offerpilot_api_key = "secret"

    response = offerpilot_client.get("/health")

    assert response.status_code == 200


def test_required_auth_without_server_key_fails_explicitly(offerpilot_client):
    offerpilot_client.app.state.settings.offerpilot_require_auth = True
    offerpilot_client.app.state.settings.offerpilot_api_key = ""

    response = offerpilot_client.get("/api/speech/providers", headers={"Authorization": "Bearer anything"})

    assert response.status_code == 401
    assert response.json() == {"error": {"code": "unauthorized", "message": "Server authentication is not configured", "retryable": False}}


def test_disallowed_origin_is_forbidden_for_simple_and_preflight_requests(offerpilot_client):
    headers = {"Origin": "https://attacker.example"}

    simple = offerpilot_client.get("/health", headers=headers)
    preflight = offerpilot_client.options(
        "/api/tts",
        headers={**headers, "Access-Control-Request-Method": "POST"},
    )

    expected = {"error": {"code": "origin_not_allowed", "message": "Origin is not allowed", "retryable": False}}
    assert simple.status_code == 403
    assert simple.json() == expected
    assert preflight.status_code == 403
    assert preflight.json() == expected
    assert "access-control-allow-origin" not in simple.headers


def test_allowed_origin_and_security_headers_are_returned(offerpilot_client):
    response = offerpilot_client.get("/health", headers={"Origin": "http://localhost:3000"})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"


def test_request_id_is_propagated_or_generated(offerpilot_client):
    supplied = offerpilot_client.get("/health", headers={"X-Request-ID": "0123456789abcdef01234567"})
    generated = offerpilot_client.get("/health")

    assert supplied.headers["x-request-id"] == "0123456789abcdef01234567"
    assert len(generated.headers["x-request-id"]) == 24


def test_unsafe_request_ids_are_replaced_and_never_logged(offerpilot_client, caplog):
    private = "private request credential"
    caplog.set_level(logging.INFO, logger="app.offerpilot.api.middleware.middleware")

    response = offerpilot_client.get("/health", headers={"X-Request-ID": private})

    assert response.status_code == 200
    assert response.headers["x-request-id"] != private
    assert len(response.headers["x-request-id"]) == 24
    assert private not in caplog.text


def test_overlong_request_id_is_replaced(offerpilot_client):
    supplied = "r" * 129

    response = offerpilot_client.get("/health", headers={"X-Request-ID": supplied})

    assert response.status_code == 200
    assert response.headers["x-request-id"] != supplied
    assert len(response.headers["x-request-id"]) == 24


def test_credential_shaped_request_ids_are_replaced_and_never_logged(offerpilot_client, caplog):
    supplied_values = [
        "sk-private-secret",
        "a" * 64,
        "Bearer_token_value",
    ]
    caplog.set_level(logging.INFO, logger="app.offerpilot.api.middleware.middleware")

    for supplied in supplied_values:
        caplog.clear()
        response = offerpilot_client.get("/health", headers={"X-Request-ID": supplied})

        assert response.status_code == 200
        assert response.headers["x-request-id"] != supplied
        assert len(response.headers["x-request-id"]) == 24
        assert supplied not in caplog.text
        records = [record for record in caplog.records if record.getMessage() == "OfferPilot HTTP request"]
        assert len(records) == 1
        assert records[0].request_id == response.headers["x-request-id"]


def test_structured_logging_contains_safe_metadata_only(offerpilot_client, caplog):
    private = "private-answer-audio-credential"
    caplog.set_level(logging.INFO, logger="app.offerpilot.api.middleware.middleware")

    response = offerpilot_client.post(
        "/api/tts?token=private-query-credential",
        content=(f'{{"text":"{private}"}}').encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer private-header-credential"},
    )

    records = [record for record in caplog.records if record.getMessage() == "OfferPilot HTTP request"]
    assert response.status_code == 503
    assert len(records) == 1
    record = records[0]
    assert record.request_id == response.headers["x-request-id"]
    assert record.http_method == "POST"
    assert record.http_path == "/api/tts"
    assert record.http_status == 503
    assert record.duration_ms >= 0
    assert record.error_code == "speech_unavailable"
    assert private not in caplog.text
    assert "private-query-credential" not in caplog.text
    assert "private-header-credential" not in caplog.text


def test_structured_logging_uses_stable_api_error_code(offerpilot_client, caplog):
    from app.offerpilot.api.errors import APIError

    @offerpilot_client.app.get("/test/stable-error")
    async def stable_error():
        raise APIError("provider_unavailable", "Try later", 503, True)

    caplog.set_level(logging.INFO, logger="app.offerpilot.api.middleware.middleware")
    response = offerpilot_client.get("/test/stable-error")

    record = next(record for record in caplog.records if record.getMessage() == "OfferPilot HTTP request")
    assert response.status_code == 503
    assert record.error_code == "provider_unavailable"


def test_origin_allowlist_is_bound_when_app_is_created(monkeypatch):
    settings = app_module.get_settings().model_copy(deep=True)
    settings.offerpilot_allowed_origins = ["https://trusted.example"]
    monkeypatch.setattr(app_module, "get_settings", lambda: settings)

    app = app_module.create_app()
    middleware_options = [item.kwargs for item in app.user_middleware if item.cls.__name__ == "CORSMiddleware"]

    assert middleware_options == [
        {
            "allow_origins": ["https://trusted.example"],
            "allow_credentials": True,
            "allow_methods": ["GET", "POST", "OPTIONS"],
            "allow_headers": ["Content-Type", "Authorization", "X-File-Name", "X-Request-ID"],
        }
    ]
