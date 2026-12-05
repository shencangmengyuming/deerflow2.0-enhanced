"""Isolated OfferPilot application dependencies shared by compatibility tests."""

import importlib

import pytest
from fastapi.testclient import TestClient

from app.offerpilot.config.settings import OfferPilotSettings
from app.offerpilot.domain.session.memory import ChatMemory
from app.offerpilot.domain.session.store import SessionStore
from app.offerpilot.infrastructure.knowledge import KnowledgeIndex


@pytest.fixture
def offerpilot_dependencies(tmp_path):
    """Override this fixture to supply test model, speech, or interview services."""
    return {
        "settings": OfferPilotSettings(
            _env_file=None,
            offerpilot_require_auth=False,
            offerpilot_api_key="",
            offerpilot_db_path=str(tmp_path / "offerpilot.db"),
        ),
        # A sentinel satisfies dependency resolution without constructing a provider.
        "model_client": object(),
        "interview_use_cases": None,
        "session_store": SessionStore(),
        "chat_memory": ChatMemory(),
        "knowledge_index": KnowledgeIndex(),
        "speech_service": None,
    }


@pytest.fixture
def offerpilot_app(offerpilot_dependencies, monkeypatch):
    """Create a fresh production router tree with explicit, isolated app state."""
    app_module = importlib.import_module("app.offerpilot.api.app")
    middleware_module = importlib.import_module("app.offerpilot.api.middleware.middleware")
    settings = offerpilot_dependencies["settings"]
    monkeypatch.setattr(app_module, "get_settings", lambda: settings)
    monkeypatch.setattr(middleware_module, "get_settings", lambda: settings)
    app = app_module.create_app()
    for name, dependency in offerpilot_dependencies.items():
        setattr(app.state, name, dependency)
    return app


@pytest.fixture
def offerpilot_client(offerpilot_app):
    """Exercise HTTP responses without running the production provider lifespan."""
    client = TestClient(offerpilot_app, raise_server_exceptions=False)
    try:
        yield client
    finally:
        client.close()
