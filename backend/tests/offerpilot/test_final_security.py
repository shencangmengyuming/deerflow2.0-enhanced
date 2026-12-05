"""Regression contracts from the final migration review."""

import json
import logging

import pytest

from .test_model_gateway import FakeChatModel, gateway_for


def test_configured_key_protects_api_even_when_auth_flag_is_false(offerpilot_client):
    settings = offerpilot_client.app.state.settings
    settings.offerpilot_api_key = "configured-key"
    settings.offerpilot_require_auth = False
    assert offerpilot_client.get("/api/speech/providers").status_code == 401
    assert offerpilot_client.get("/api/speech/providers", headers={"Authorization": "Bearer configured-key"}).status_code == 200


@pytest.mark.parametrize("path", ["/api/knowledge/entries", "/api/knowledge/search?q=redis"])
def test_private_knowledge_has_no_public_read_api(offerpilot_client, path):
    assert offerpilot_client.get(path).status_code == 404


@pytest.mark.parametrize("path", ["/health", "/health/live", "/health/ready", "/api/speech/providers"])
def test_all_responses_prevent_storage(offerpilot_client, path):
    assert offerpilot_client.get(path).headers.get("cache-control") == "no-store"


def test_health_probes_have_identical_go_field_sets(offerpilot_client):
    full = offerpilot_client.get("/health").json()
    for path in ("/health/live", "/health/ready"):
        assert offerpilot_client.get(path).json().keys() == full.keys()


@pytest.mark.parametrize("headers", [{}, {"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"}])
def test_options_is_204_without_authentication(offerpilot_client, headers):
    offerpilot_client.app.state.settings.offerpilot_api_key = "configured-key"
    response = offerpilot_client.options("/api/tts", headers=headers)
    assert response.status_code == 204
    assert response.content == b""


def test_recovery_is_decorated_logged_and_has_no_private_path(offerpilot_client, caplog):
    @offerpilot_client.app.get("/test/private/{secret}")
    async def failure(secret: str):
        raise RuntimeError(secret)

    caplog.set_level(logging.INFO)
    response = offerpilot_client.get("/test/private/private-secret")
    assert response.status_code == 500
    assert response.headers.get("x-request-id")
    assert response.headers.get("x-content-type-options") == "nosniff"
    assert response.headers.get("cache-control") == "no-store"
    records = [record for record in caplog.records if record.getMessage() == "OfferPilot HTTP request"]
    assert len(records) == 1
    assert records[0].http_path == "/test/private/{secret}"
    assert records[0].error_code == "internal"


def test_unknown_route_logs_no_untrusted_path(offerpilot_client, caplog):
    caplog.set_level(logging.INFO, logger="app.offerpilot.api.middleware.middleware")
    offerpilot_client.get("/private-credential-in-url?token=secret")
    records = [record for record in caplog.records if record.getMessage() == "OfferPilot HTTP request"]
    assert len(records) == 1
    assert records[0].http_path == "unmatched"


def test_runtime_log_formatter_retains_safe_structured_fields():
    from app.offerpilot.api.middleware import middleware

    formatter = getattr(middleware, "SafeJSONFormatter", logging.Formatter)()
    record = logging.LogRecord("offerpilot", logging.INFO, "", 1, "OfferPilot HTTP request", (), None)
    record.request_id = "0123456789abcdef01234567"
    record.http_status = 503
    record.http_path = "/api/tts"
    rendered = formatter.format(record)
    assert rendered.startswith("{")
    assert json.loads(rendered)["http_status"] == 503


@pytest.mark.parametrize("name", ["openai", "openai._base_client", "httpx", "httpcore", "websockets.client"])
def test_model_rejects_unsafe_provider_logging(name):
    import asyncio

    from app.offerpilot.model_gateway import ModelUnavailableError

    target = logging.getLogger(name)
    old = target.level
    target.setLevel(logging.DEBUG)
    try:
        with pytest.raises(ModelUnavailableError):
            asyncio.run(gateway_for(FakeChatModel()).generate_text([]))
    finally:
        target.setLevel(old)


def test_entrypoint_disables_access_logs_and_formats_metadata(monkeypatch):
    import run_offerpilot

    config = {}
    monkeypatch.setattr(run_offerpilot.uvicorn, "run", lambda *args, **kwargs: config.update(kwargs))
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    states = {name: (logging.getLogger(name).level, logging.getLogger(name).disabled) for name in ("openai", "httpx", "httpcore", "websockets", "aiohttp", "uvicorn.access")}
    try:
        run_offerpilot.main()
    finally:
        root.handlers = handlers
        root.setLevel(level)
        for name, (old_level, disabled) in states.items():
            logging.getLogger(name).setLevel(old_level)
            logging.getLogger(name).disabled = disabled
    assert config.get("access_log") is False
    assert config.get("log_config") is None


@pytest.mark.parametrize("module", ["app.offerpilot.infrastructure.llm.client", "app.offerpilot.infrastructure.llm.mock_client", "app.offerpilot.infrastructure.agents.stub_agents"])
def test_legacy_fabrication_entrypoints_are_not_importable(module):
    import importlib

    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(module)
