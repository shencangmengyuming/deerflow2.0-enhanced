"""Offline provider check and explicitly opt-in speech roundtrip."""

import asyncio
import io
import os
import wave

import pytest

from app.offerpilot.api.app import _speech_service
from app.offerpilot.config.settings import OfferPilotSettings, get_settings


@pytest.mark.skipif(os.environ.get("OFFERPILOT_LIVE_SMOKE") != "1", reason="Live speech smoke requires OFFERPILOT_LIVE_SMOKE=1")
def test_speech_service():
    async def run():
        service = _speech_service(get_settings())
        assert service is not None, "Selected speech provider is not configured"
        audio = await service.synthesize("你好，这是语音验证。", format="wav")
        with wave.open(io.BytesIO(audio), "rb") as wav:
            assert wav.getnframes() > 0
        assert (await service.transcribe(audio, format="audio/wav", language="zh")).strip()

    asyncio.run(run())


def test_provider_info():
    settings = OfferPilotSettings(_env_file=None, offerpilot_speech_provider="mimo", mimo_api_key="")
    assert _speech_service(settings) is None
