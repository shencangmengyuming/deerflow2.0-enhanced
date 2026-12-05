"""Provider wire fixtures copied from Go contracts; transports stay offline."""

import asyncio
import base64
import io
import json
import wave

import httpx
import pytest

from app.offerpilot.infrastructure.speech.speech_service import MimoSpeechService, UnsupportedAudioError, XunfeiSpeechService
from app.offerpilot.infrastructure.speech.xunfei_client import XunfeiASR, XunfeiConfig, XunfeiProviderUnavailableError, XunfeiTTS

from .speech_fakes import StreamClient


def test_mimo_stops_reading_at_response_byte_limit(monkeypatch):
    from app.offerpilot.infrastructure.speech.speech_service import InvalidSpeechResponseError

    read = 0
    closed = False

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            nonlocal read
            for _ in range(40):
                read += 1
                yield b"x" * (1 << 20)

        async def aclose(self):
            nonlocal closed
            closed = True

    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=Body()))
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=transport, **kwargs))
    with pytest.raises(InvalidSpeechResponseError):
        asyncio.run(MimoSpeechService("fake", "https://offline.invalid/v1").synthesize("Fixture"))
    assert read == 33
    assert closed


def test_mimo_asr_uses_go_json_protocol(monkeypatch):
    captured = {}

    class Client(StreamClient):
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, url, **kwargs):
            captured.update(url=url, **kwargs)
            return httpx.Response(200, json={"text": "recognized"})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: Client())
    assert asyncio.run(MimoSpeechService("key", "https://mimo.example/v1").transcribe(b"wav", language="auto")) == "recognized"
    assert captured["url"] == "https://mimo.example/v1/chat/completions"
    assert captured["headers"]["api-key"] == "key"
    assert captured["json"] == {"model": "mimo-v2.5-asr", "messages": [{"role": "user", "content": [{"type": "input_audio", "input_audio": {"data": "data:audio/wav;base64,d2F2"}}]}], "asr_options": {"language": "auto"}}


def test_mimo_tts_decodes_go_base64_audio(monkeypatch):
    captured = {}

    class Client(StreamClient):
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, url, **kwargs):
            captured.update(url=url, **kwargs)
            return httpx.Response(200, json={"choices": [{"message": {"audio": {"data": "YXVkaW8="}}}]}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: Client())
    audio = asyncio.run(MimoSpeechService("key", "https://mimo.example/v1").synthesize("question"))
    assert audio == b"audio"
    assert captured["url"] == "https://mimo.example/v1/chat/completions"
    assert captured["json"] == {
        "model": "mimo-v2.5-tts",
        "messages": [{"role": "user", "content": "用自然、清晰、适合中文面试反馈的语气朗读。"}, {"role": "assistant", "content": "question"}],
        "audio": {"format": "wav", "voice": "mimo_default"},
    }


def test_xunfei_rejects_undecodable_audio_before_transport(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("audio must be rejected before transport")

    monkeypatch.setattr("websockets.connect", forbidden)
    with pytest.raises(UnsupportedAudioError):
        asyncio.run(XunfeiSpeechService("app", "key", "secret").transcribe(b"not-wave"))


def test_xunfei_service_returns_real_wave_container():
    service = XunfeiSpeechService("app", "key", "secret")

    async def pcm(*args, **kwargs):
        return b"\x00\x00\x01\x00"

    service.tts.synthesize = pcm
    result = asyncio.run(service.synthesize("question"))
    assert result[:4] == b"RIFF"
    with wave.open(io.BytesIO(result)) as audio:
        assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (1, 2, 16000)
        assert audio.readframes(2) == b"\x00\x00\x01\x00"


class Socket:
    def __init__(self, frames):
        self.frames = iter(frames)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def send(self, data):
        pass

    async def recv(self):
        value = next(self.frames, None)
        if value is None:
            raise TimeoutError
        return json.dumps(value)


@pytest.mark.parametrize("kind", ["asr", "tts"])
def test_xunfei_never_accepts_partial_response_without_terminal_frame(monkeypatch, kind):
    frame = {"code": 0, "data": {"status": 1, "result": {"ws": [{"cw": [{"w": "partial"}]}]}, "audio": base64.b64encode(b"\x00\x00").decode()}}
    monkeypatch.setattr("websockets.connect", lambda *args, **kwargs: Socket([frame]))
    config = XunfeiConfig("app", "key", "secret")
    with pytest.raises(XunfeiProviderUnavailableError):
        asyncio.run(XunfeiASR(config).transcribe(b"pcm") if kind == "asr" else XunfeiTTS(config).synthesize("question"))


def test_xunfei_asr_recognizes_terminal_frame_during_audio_send(monkeypatch):
    terminal = {"code": 0, "data": {"status": 2, "result": {"ws": [{"cw": [{"w": "complete"}]}]}}}
    monkeypatch.setattr("websockets.connect", lambda *args, **kwargs: Socket([terminal]))
    assert asyncio.run(XunfeiASR(XunfeiConfig("app", "key", "secret")).transcribe(b"pcm")) == "complete"


@pytest.mark.parametrize("kind", ["asr", "tts"])
@pytest.mark.parametrize("status", [302, 307])
def test_mimo_rejects_redirect_even_with_success_shaped_body(monkeypatch, kind, status):
    from app.offerpilot.infrastructure.speech.speech_service import ProviderRejectedError

    body = {"text": "redirect incorrectly accepted PRIVATE_PROVIDER_SENTINEL", "choices": [{"message": {"audio": {"data": "YXVkaW8="}}}]}
    transport = httpx.MockTransport(lambda request: httpx.Response(status, json=body, headers={"location": "https://offline.invalid/private"}))
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=transport, **kwargs))
    service = MimoSpeechService("fake", "https://offline.invalid/v1")
    with pytest.raises(ProviderRejectedError) as error:
        asyncio.run(service.transcribe(b"wav") if kind == "asr" else service.synthesize("Fixture"))
    assert error.value.status_code == status
    assert "PRIVATE_PROVIDER_SENTINEL" not in str(error.value)
