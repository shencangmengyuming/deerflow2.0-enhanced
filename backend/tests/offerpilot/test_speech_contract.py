"""Go-compatible speech HTTP contracts without external provider calls."""

import asyncio
import base64
import io
import wave
from dataclasses import replace

import httpx
import pytest

from app.offerpilot.api.dependencies import OfferPilotServices
from app.offerpilot.infrastructure.speech.speech_service import (
    EmptyTranscriptError,
    InvalidSpeechResponseError,
    ProviderRejectedError,
    ProviderUnavailableError,
    UnsupportedAudioError,
)

from .speech_fakes import StreamClient


def valid_wave():
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x00\x00" * 32)
    return output.getvalue()


class FakeSpeech:
    def __init__(self) -> None:
        self.transcribed_audio: bytes | None = None
        self.transcribed_format: str | None = None
        self.transcribed_filename: str | None = None
        self.synthesized_text: str | None = None
        self.synthesized_voice: str | None = None
        self.synthesized_format: str | None = None
        self.failure: Exception | None = None

    async def transcribe(
        self,
        audio_data: bytes,
        format: str = "audio/wav",
        language: str = "zh",
        filename: str | None = None,
    ) -> str:
        if self.failure:
            raise self.failure
        self.transcribed_audio = audio_data
        self.transcribed_format = format
        self.transcribed_filename = filename
        return "转写结果"

    async def synthesize(self, text: str, voice: str | None = None, **kwargs) -> bytes:
        if self.failure:
            raise self.failure
        self.synthesized_text = text
        self.synthesized_voice = voice
        self.synthesized_format = kwargs.get("format")
        return b"audio-result"


@pytest.fixture
def speech_client(offerpilot_client):
    fake = FakeSpeech()
    offerpilot_client.app.state.settings.offerpilot_speech_provider = "mimo"
    services = OfferPilotServices(settings=offerpilot_client.app.state.settings, speech_service=fake)
    offerpilot_client.app.state.offerpilot_services = services
    offerpilot_client.app.state.speech_service = fake
    return offerpilot_client, fake


def test_tts_uses_text_voice_and_format(speech_client):
    client, fake = speech_client
    response = client.post("/api/tts", json={"text": "第一道问题", "voice": "xiaoyan", "format": "mp3"})

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.headers["cache-control"] == "no-store"
    assert response.content == b"audio-result"
    assert fake.synthesized_text == "第一道问题"
    assert fake.synthesized_voice == "xiaoyan"
    assert fake.synthesized_format == "mp3"


def test_tts_defaults_to_wav_for_every_provider(speech_client):
    client, fake = speech_client

    response = client.post("/api/tts", json={"text": "第一道问题"})

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
    assert fake.synthesized_format == "wav"


def test_tts_rejects_legacy_input_and_unknown_fields(speech_client):
    client, fake = speech_client
    response = client.post("/api/tts", json={"input": "旧字段", "speed": 50})

    assert response.status_code == 400
    assert response.json() == {"error": "Invalid JSON"}
    assert fake.synthesized_text is None


def test_tts_preserves_legacy_validation_and_character_limit(speech_client):
    client, fake = speech_client
    empty = client.post("/api/tts", json={"text": "   "})
    oversized = client.post("/api/tts", json={"text": "好" * 5001})

    assert empty.status_code == 400
    assert empty.json() == {"error": "text is required"}
    assert oversized.status_code == 413
    assert oversized.json() == {"error": "text exceeds 5000 characters"}
    assert fake.synthesized_text is None


def test_tts_bounds_json_before_decoding(speech_client):
    client, _ = speech_client
    client.app.state.settings.offerpilot_max_json_bytes = 32
    response = client.post("/api/tts", content=b'{"text":"' + b"x" * 40 + b'"}', headers={"Content-Type": "application/json"})

    assert response.status_code == 413
    assert response.json() == {"error": "request body exceeds 32 bytes"}


def test_tts_rejects_unsupported_format(speech_client):
    client, fake = speech_client
    response = client.post("/api/tts", json={"text": "问题", "format": "ogg"})

    assert response.status_code == 502
    assert response.json() == {"error": "Speech synthesis failed"}
    assert fake.synthesized_text is None


def test_xunfei_rejects_mp3_instead_of_mislabeling_pcm(speech_client):
    client, fake = speech_client
    client.app.state.settings.offerpilot_speech_provider = "xunfei"

    response = client.post("/api/tts", json={"text": "问题", "format": "mp3"})

    assert response.status_code == 502
    assert response.json() == {"error": "Speech synthesis failed"}
    assert fake.synthesized_text is None


def test_mimo_tts_passes_requested_format_to_provider(monkeypatch):
    from app.offerpilot.infrastructure.speech.speech_service import MimoSpeechService

    captured = {}

    class Client(StreamClient):
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, *, json, headers):
            captured.update({"url": url, "json": json, "headers": headers})
            return httpx.Response(200, json={"choices": [{"message": {"audio": {"data": "bXAz"}}}]}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: Client())
    service = MimoSpeechService("secret", "https://speech.example")

    audio = asyncio.run(service.synthesize("问题", "voice-a", format="mp3"))

    assert audio == b"mp3"
    assert captured["json"]["audio"]["format"] == "mp3"


def test_transcribe_accepts_raw_audio(speech_client):
    client, fake = speech_client
    response = client.post(
        "/api/transcribe",
        content=b"audio-bytes",
        headers={"Content-Type": "audio/webm", "X-File-Name": "answer.webm"},
    )

    assert response.status_code == 200
    assert response.json() == {"text": "转写结果"}
    assert fake.transcribed_audio == b"audio-bytes"
    assert fake.transcribed_format == "audio/webm"
    assert fake.transcribed_filename == "answer.webm"


@pytest.mark.parametrize(
    ("content_type", "filename", "expected_mime"),
    [
        ("application/octet-stream", "answer.WAV", "audio/wav"),
        (None, "answer.mp3", "audio/mpeg"),
    ],
)
def test_mimo_transcribe_normalizes_weak_or_missing_mime_from_filename(
    monkeypatch,
    content_type,
    filename,
    expected_mime,
):
    from app.offerpilot.infrastructure.speech.speech_service import MimoSpeechService

    captured = {}

    class Client(StreamClient):
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, *, json, headers):
            captured.update({"url": url, "json": json, "headers": headers})
            return httpx.Response(
                200,
                json={"text": "转写结果"},
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: Client())
    service = MimoSpeechService("secret", "https://speech.example")

    text = asyncio.run(
        service.transcribe(
            b"audio",
            format=content_type,
            filename=filename,
            language="auto",
        )
    )

    assert text == "转写结果"
    assert captured["json"]["messages"][0]["content"][0]["input_audio"]["data"] == f"data:{expected_mime};base64," + base64.b64encode(b"audio").decode()


def test_mimo_transcribe_rejects_unsupported_audio_before_provider_work(monkeypatch):
    from app.offerpilot.infrastructure.speech.speech_service import MimoSpeechService

    provider_called = False

    class Client(StreamClient):
        async def __aenter__(self):
            nonlocal provider_called
            provider_called = True
            return self

        async def __aexit__(self, *args):
            return None

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: Client())
    service = MimoSpeechService("secret", "https://speech.example")

    with pytest.raises(UnsupportedAudioError):
        asyncio.run(
            service.transcribe(
                b"audio",
                format="audio/webm",
                filename="answer.webm",
            )
        )

    assert provider_called is False


def test_transcribe_requires_and_bounds_raw_audio(speech_client):
    client, fake = speech_client
    client.app.state.settings.offerpilot_max_audio_bytes = 4

    empty = client.post("/api/transcribe", content=b"", headers={"Content-Type": "audio/webm"})
    oversized = client.post("/api/transcribe", content=b"12345", headers={"Content-Type": "audio/webm"})

    assert empty.status_code == 400
    assert empty.json() == {"error": "audio body is required"}
    assert oversized.status_code == 413
    assert oversized.json() == {"error": "request body exceeds 4 bytes"}
    assert fake.transcribed_audio is None


def test_missing_speech_configuration_is_explicit_and_legacy(offerpilot_client):
    offerpilot_client.app.state.offerpilot_services = replace(OfferPilotServices(settings=offerpilot_client.app.state.settings), speech_service=None)
    offerpilot_client.app.state.speech_service = None

    transcribe = offerpilot_client.post("/api/transcribe", content=b"audio", headers={"Content-Type": "audio/webm"})
    tts = offerpilot_client.post("/api/tts", json={"text": "问题"})

    assert transcribe.status_code == 503
    assert transcribe.json() == {"error": "语音识别服务尚未配置，请联系管理员", "retryable": False}
    assert tts.status_code == 503
    assert tts.json() == {"error": "Speech model is not configured"}


def test_provider_failures_are_legacy_but_sanitized(speech_client):
    client, fake = speech_client
    fake.failure = RuntimeError("https://provider.example?api-key=private-secret")

    transcribe = client.post("/api/transcribe", content=b"audio", headers={"Content-Type": "audio/webm"})
    tts = client.post("/api/tts", json={"text": "问题"})

    assert transcribe.status_code == 502
    assert transcribe.json() == {"error": "语音识别服务暂时不可用，请重试", "retryable": True}
    assert tts.status_code == 502
    assert tts.json() == {"error": "Speech synthesis failed"}
    assert "private-secret" not in transcribe.text + tts.text


@pytest.mark.parametrize(
    ("failure", "status", "message", "retryable"),
    [
        (UnsupportedAudioError(), 415, "当前录音格式无法识别，请重新录制", False),
        (EmptyTranscriptError(), 422, "未识别到有效语音，请重新录制", False),
        (ProviderRejectedError(400), 422, "录音无法被语音服务处理，请重新录制", False),
        (ProviderRejectedError(401), 503, "语音识别服务配置异常，请联系管理员", False),
        (ProviderRejectedError(403), 503, "语音识别服务配置异常，请联系管理员", False),
        (ProviderUnavailableError(), 503, "语音识别服务暂时不可用，请重试", True),
        (InvalidSpeechResponseError(), 502, "语音识别服务响应异常，请重试", True),
    ],
)
def test_transcribe_maps_typed_failures_to_go_legacy_contract(
    speech_client,
    failure,
    status,
    message,
    retryable,
):
    client, fake = speech_client
    fake.failure = failure

    response = client.post(
        "/api/transcribe",
        content=b"audio",
        headers={"Content-Type": "audio/wav", "X-File-Name": "answer.wav"},
    )

    assert response.status_code == status
    assert response.json() == {"error": message, "retryable": retryable}


def test_mimo_transcribe_rejects_empty_or_invalid_provider_response(monkeypatch):
    from app.offerpilot.infrastructure.speech.speech_service import MimoSpeechService

    responses = iter(
        [
            httpx.Response(
                200,
                json={"text": "   "},
                request=httpx.Request("POST", "https://speech.example/v1/audio/transcriptions"),
            ),
            httpx.Response(
                200,
                content=b"not-json",
                request=httpx.Request("POST", "https://speech.example/v1/audio/transcriptions"),
            ),
        ]
    )

    class Client(StreamClient):
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, *args, **kwargs):
            return next(responses)

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: Client())
    service = MimoSpeechService("secret", "https://speech.example")

    with pytest.raises(EmptyTranscriptError):
        asyncio.run(service.transcribe(b"audio", filename="answer.wav"))
    with pytest.raises(InvalidSpeechResponseError):
        asyncio.run(service.transcribe(b"audio", filename="answer.wav"))


@pytest.mark.parametrize("payload", [{}, {"text": None}, {"text": " \n "}])
def test_mimo_transcribe_treats_valid_response_without_usable_text_as_empty(monkeypatch, payload):
    from app.offerpilot.infrastructure.speech.speech_service import MimoSpeechService

    class Client(StreamClient):
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, **kwargs):
            return httpx.Response(200, json=payload, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: Client())
    service = MimoSpeechService("secret", "https://speech.example")

    with pytest.raises(EmptyTranscriptError):
        asyncio.run(service.transcribe(b"audio", filename="answer.wav"))


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("  choices transcript  ", "choices transcript"),
        ([{"text": "part one "}, {"text": "part two"}], "part one part two"),
    ],
)
def test_mimo_transcribe_uses_go_choices_content_fallback(monkeypatch, content, expected):
    from app.offerpilot.infrastructure.speech.speech_service import MimoSpeechService

    class Client(StreamClient):
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, **kwargs):
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": content}}]},
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: Client())
    service = MimoSpeechService("secret", "https://speech.example")

    assert asyncio.run(service.transcribe(b"audio", filename="answer.wav")) == expected


@pytest.mark.parametrize("payload", [[], {"choices": "not-a-list"}])
def test_mimo_transcribe_rejects_malformed_response_shape(monkeypatch, payload):
    from app.offerpilot.infrastructure.speech.speech_service import MimoSpeechService

    class Client(StreamClient):
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, **kwargs):
            return httpx.Response(200, json=payload, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: Client())
    service = MimoSpeechService("secret", "https://speech.example")

    with pytest.raises(InvalidSpeechResponseError):
        asyncio.run(service.transcribe(b"audio", filename="answer.wav"))


@pytest.mark.parametrize(
    ("status", "error_type"),
    [
        (401, ProviderRejectedError),
        (400, ProviderRejectedError),
        (429, ProviderUnavailableError),
        (503, ProviderUnavailableError),
    ],
)
def test_mimo_transcribe_raises_sanitized_typed_http_failures(monkeypatch, status, error_type):
    from app.offerpilot.infrastructure.speech.speech_service import MimoSpeechService

    private = "https://provider.example?api-key=private-secret"

    class Client(StreamClient):
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, **kwargs):
            return httpx.Response(
                status,
                text=private,
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: Client())
    service = MimoSpeechService("secret", "https://speech.example")

    with pytest.raises(error_type) as caught:
        asyncio.run(service.transcribe(b"audio", filename="answer.wav"))

    assert "private-secret" not in str(caught.value)
    assert "provider.example" not in str(caught.value)


@pytest.mark.parametrize(
    ("provider_failure", "expected_type", "expected_status"),
    [
        ("empty", EmptyTranscriptError, None),
        ("rejected", ProviderRejectedError, 400),
        ("configuration", ProviderRejectedError, 401),
        ("unavailable", ProviderUnavailableError, None),
        ("invalid", InvalidSpeechResponseError, None),
        ("unknown", ProviderUnavailableError, None),
    ],
)
def test_xunfei_transcribe_normalizes_all_provider_outcomes(
    monkeypatch,
    provider_failure,
    expected_type,
    expected_status,
):
    from app.offerpilot.infrastructure.speech import xunfei_client
    from app.offerpilot.infrastructure.speech.speech_service import XunfeiSpeechService

    service = XunfeiSpeechService("app", "key", "secret")

    async def transcribe(*args):
        if provider_failure == "empty":
            return "   "
        if provider_failure == "rejected":
            raise xunfei_client.XunfeiProviderRejectedError(10001, configuration=False)
        if provider_failure == "configuration":
            raise xunfei_client.XunfeiProviderRejectedError(10005, configuration=True)
        if provider_failure == "unavailable":
            raise xunfei_client.XunfeiProviderUnavailableError()
        if provider_failure == "invalid":
            raise xunfei_client.XunfeiInvalidResponseError()
        raise RuntimeError("https://provider.example?api-key=private-secret")

    monkeypatch.setattr(service.asr, "transcribe", transcribe)

    with pytest.raises(expected_type) as caught:
        asyncio.run(service.transcribe(valid_wave(), filename="answer.wav"))

    if expected_status is not None:
        assert caught.value.status_code == expected_status
    assert "private-secret" not in str(caught.value)
    assert "provider.example" not in str(caught.value)


def test_xunfei_empty_transcript_uses_public_legacy_route_envelope(speech_client, monkeypatch):
    from app.offerpilot.infrastructure.speech.speech_service import XunfeiSpeechService

    client, _ = speech_client
    service = XunfeiSpeechService("app", "key", "secret")

    async def transcribe(*args):
        return ""

    monkeypatch.setattr(service.asr, "transcribe", transcribe)
    client.app.state.offerpilot_services = replace(
        client.app.state.offerpilot_services,
        speech_service=service,
    )

    response = client.post(
        "/api/transcribe",
        content=valid_wave(),
        headers={"Content-Type": "audio/wav", "X-File-Name": "answer.wav"},
    )

    assert response.status_code == 422
    assert response.json() == {"error": "未识别到有效语音，请重新录制", "retryable": False}


@pytest.mark.parametrize(
    ("payload", "configuration"),
    [
        ('{"code":10005,"message":"private credential detail"}', True),
        ('{"code":10001,"message":"private audio detail"}', False),
    ],
)
def test_xunfei_low_level_classifies_structured_provider_codes_without_detail(payload, configuration):
    from app.offerpilot.infrastructure.speech.xunfei_client import (
        XunfeiProviderRejectedError,
        _parse_asr_response,
    )

    with pytest.raises(XunfeiProviderRejectedError) as caught:
        _parse_asr_response(payload)

    assert caught.value.configuration is configuration
    assert "private" not in str(caught.value)


@pytest.mark.parametrize(
    "payload",
    [
        "not-json",
        "[]",
        "{}",
        '{"code":0,"data":[]}',
    ],
)
def test_xunfei_low_level_rejects_malformed_response(payload):
    from app.offerpilot.infrastructure.speech.xunfei_client import (
        XunfeiInvalidResponseError,
        _parse_asr_response,
    )

    with pytest.raises(XunfeiInvalidResponseError):
        _parse_asr_response(payload)
