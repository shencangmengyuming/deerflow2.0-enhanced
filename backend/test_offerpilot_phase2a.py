"""Explicitly opt-in configured-model smoke; never uses the default database."""

import os

import pytest
from fastapi.testclient import TestClient

from app.offerpilot.api.app import create_app
from app.offerpilot.config import settings as settings_module


@pytest.mark.skipif(os.environ.get("OFFERPILOT_LIVE_SMOKE") != "1", reason="Live configured-model smoke requires OFFERPILOT_LIVE_SMOKE=1")
def test_interview_flow(tmp_path, monkeypatch):
    settings = settings_module.OfferPilotSettings(offerpilot_db_path=str(tmp_path / "live-smoke.db"))
    monkeypatch.setattr(settings_module, "_settings", settings)
    headers = {"Authorization": f"Bearer {settings.offerpilot_api_key}"} if settings.offerpilot_api_key else {}
    with TestClient(create_app(), headers=headers) as client:
        response = client.post(
            "/api/interview",
            json={
                "action": "start",
                "clientSessionId": "live-smoke",
                "config": {"questionCount": 1},
                "materials": {"jd": {"text": "Backend engineer working on API transactions and recovery."}},
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert body["state"] == "questioning"
        assert body["question"]["text"].strip()
