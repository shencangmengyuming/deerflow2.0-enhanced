"""Unified speech service with provider switching (Mimo/Xunfei)."""

import io
import struct
import wave
from abc import ABC, abstractmethod
from enum import Enum

import httpx


class SpeechTranscriptionError(Exception):
    """Safe base error for transcription failures exposed to the API layer."""


class UnsupportedAudioError(SpeechTranscriptionError):
    """The supplied content type and filename do not identify supported audio."""


class EmptyTranscriptError(SpeechTranscriptionError):
    """The provider accepted the audio but returned no usable transcript."""


class ProviderRejectedError(SpeechTranscriptionError):
    """The provider rejected a non-retryable transcription request."""

    def __init__(self, status_code: int) -> None:
        super().__init__("speech provider rejected the request")
        self.status_code = status_code


class ProviderUnavailableError(SpeechTranscriptionError):
    """The provider cannot currently serve the transcription request."""


class InvalidSpeechResponseError(SpeechTranscriptionError):
    """The provider returned a response that cannot be safely consumed."""


def _normalized_audio_mime(content_type: str | None, filename: str | None) -> str:
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    name = (filename or "").strip().lower()
    if mime in {"audio/wav", "audio/x-wav"} or name.endswith(".wav"):
        return "audio/wav"
    if mime in {"audio/mpeg", "audio/mp3"} or name.endswith(".mp3"):
        return "audio/mpeg"
    raise UnsupportedAudioError("unsupported audio format")


def _mimo_transcript(result: object) -> str:
    if not isinstance(result, dict):
        raise InvalidSpeechResponseError("speech provider returned an invalid response")

    direct = result.get("text")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()

    choices = result.get("choices")
    if choices is None:
        raise EmptyTranscriptError("empty transcript")
    if not isinstance(choices, list):
        raise InvalidSpeechResponseError("speech provider returned an invalid response")
    if not choices:
        raise EmptyTranscriptError("empty transcript")

    first = choices[0]
    if not isinstance(first, dict):
        raise InvalidSpeechResponseError("speech provider returned an invalid response")
    message = first.get("message")
    if not isinstance(message, dict):
        raise InvalidSpeechResponseError("speech provider returned an invalid response")
    content = message.get("content")
    if isinstance(content, str):
        transcript = content.strip()
    elif isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if not isinstance(part, dict):
                raise InvalidSpeechResponseError("speech provider returned an invalid response")
            text = part.get("text")
            if text is not None and not isinstance(text, str):
                raise InvalidSpeechResponseError("speech provider returned an invalid response")
            parts.append(text or "")
        transcript = "".join(parts).strip()
    elif content is None:
        transcript = ""
    else:
        raise InvalidSpeechResponseError("speech provider returned an invalid response")
    if not transcript:
        raise EmptyTranscriptError("empty transcript")
    return transcript


class SpeechProvider(str, Enum):
    """Speech service providers."""

    MIMO = "mimo"
    XUNFEI = "xunfei"


class SpeechServiceInterface(ABC):
    """Abstract interface for speech services."""

    @abstractmethod
    async def transcribe(
        self,
        audio_data: bytes,
        format: str | None = "audio/wav",
        language: str = "zh",
        filename: str | None = None,
    ) -> str:
        """Transcribe audio to text."""
        pass

    @abstractmethod
    async def synthesize(self, text: str, voice: str | None = None, **kwargs) -> bytes:
        """Synthesize text to speech."""
        pass


class MimoSpeechService(SpeechServiceInterface):
    """Mimo speech service implementation."""

    def __init__(self, api_key: str, base_url: str, asr_model: str = None, tts_model: str = None, tts_voice: str = None):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.asr_model = asr_model or "whisper-1"
        self.tts_model = tts_model or "tts-1"
        self.default_voice = tts_voice or "alloy"

    async def transcribe(
        self,
        audio_data: bytes,
        format: str | None = "audio/wav",
        language: str = "zh",
        filename: str | None = None,
    ) -> str:
        """Transcribe audio using Mimo ASR."""
        mime = _normalized_audio_mime(format, filename)
        upload_name = filename or ("audio.mp3" if mime == "audio/mpeg" else "audio.wav")
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                files = {"file": (upload_name, audio_data, mime)}
                data = {"model": self.asr_model, "language": language}
                headers = {"Authorization": f"Bearer {self.api_key}"}
                response = await client.post(
                    f"{self.base_url}/v1/audio/transcriptions",
                    files=files,
                    data=data,
                    headers=headers,
                )
        except httpx.RequestError:
            raise ProviderUnavailableError("speech provider is temporarily unavailable") from None

        if response.status_code >= 400:
            if response.status_code in {408, 429} or response.status_code >= 500:
                raise ProviderUnavailableError("speech provider is temporarily unavailable")
            raise ProviderRejectedError(response.status_code)
        try:
            result = response.json()
        except (ValueError, TypeError):
            raise InvalidSpeechResponseError("speech provider returned an invalid response") from None
        return _mimo_transcript(result)

    async def synthesize(self, text: str, voice: str | None = None, **kwargs) -> bytes:
        """Synthesize speech using Mimo TTS."""
        output_format = kwargs.get("format") or "mp3"
        async with httpx.AsyncClient(timeout=60.0) as client:
            payload = {
                "model": self.tts_model,
                "input": text,
                "voice": voice or self.default_voice,
                "response_format": output_format,
            }
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }

            response = await client.post(
                f"{self.base_url}/v1/audio/speech",
                json=payload,
                headers=headers,
            )

            response.raise_for_status()
            return response.content


class XunfeiSpeechService(SpeechServiceInterface):
    """Xunfei speech service implementation."""

    def __init__(self, app_id: str, api_key: str, api_secret: str, default_voice: str = "xiaoyan"):
        from app.offerpilot.infrastructure.speech.xunfei_client import (
            XunfeiASR,
            XunfeiConfig,
            XunfeiTTS,
        )

        self.config = XunfeiConfig(app_id, api_key, api_secret)
        self.asr = XunfeiASR(self.config)
        self.tts = XunfeiTTS(self.config)
        self.default_voice = default_voice

    def _convert_to_pcm_16k(self, audio_data: bytes) -> bytes:
        """
        Convert WAV audio to 16kHz 16-bit mono PCM.

        Args:
            audio_data: Input audio bytes (WAV format)

        Returns:
            PCM audio data at 16kHz
        """
        try:
            # Try to parse as WAV
            with wave.open(io.BytesIO(audio_data), "rb") as wav:
                channels = wav.getnchannels()
                sample_width = wav.getsampwidth()
                framerate = wav.getframerate()
                frames = wav.readframes(wav.getnframes())

                # Convert to mono if stereo
                if channels == 2:
                    # Convert stereo to mono by averaging channels
                    if sample_width == 2:  # 16-bit
                        samples = struct.unpack(f"<{len(frames) // 2}h", frames)
                        mono_samples = [(samples[i] + samples[i + 1]) // 2 for i in range(0, len(samples), 2)]
                        frames = struct.pack(f"<{len(mono_samples)}h", *mono_samples)
                    channels = 1

                # Simple downsampling if needed (just take every Nth sample)
                if framerate != 16000:
                    if sample_width == 2:  # 16-bit
                        samples = struct.unpack(f"<{len(frames) // 2}h", frames)
                        step = framerate / 16000
                        resampled = [samples[int(i * step)] for i in range(int(len(samples) / step))]
                        frames = struct.pack(f"<{len(resampled)}h", *resampled)

                return frames
        except Exception:
            # If it's not a WAV or conversion fails, assume it's already PCM
            return audio_data

    async def transcribe(
        self,
        audio_data: bytes,
        format: str | None = "audio/wav",
        language: str = "zh",
        filename: str | None = None,
    ) -> str:
        """Transcribe audio using Xunfei ASR."""
        from app.offerpilot.infrastructure.speech.xunfei_client import (
            XunfeiInvalidResponseError,
            XunfeiProviderRejectedError,
            XunfeiProviderUnavailableError,
        )

        _normalized_audio_mime(format, filename)
        # Map language codes
        lang_map = {"zh": "zh_cn", "en": "en_us", "auto": "zh_cn"}
        xf_language = lang_map.get(language, "zh_cn")

        # Convert audio to 16kHz PCM
        pcm_data = self._convert_to_pcm_16k(audio_data)

        # Use PCM format for Xunfei
        xf_format = "audio/L16;rate=16000"

        try:
            text = await self.asr.transcribe(pcm_data, xf_format, xf_language)
        except XunfeiProviderRejectedError as error:
            raise ProviderRejectedError(401 if error.configuration else 400) from None
        except XunfeiProviderUnavailableError:
            raise ProviderUnavailableError("speech provider is temporarily unavailable") from None
        except XunfeiInvalidResponseError:
            raise InvalidSpeechResponseError("speech provider returned an invalid response") from None
        except Exception:
            raise ProviderUnavailableError("speech provider is temporarily unavailable") from None
        if not isinstance(text, str):
            raise InvalidSpeechResponseError("speech provider returned an invalid response")
        text = text.strip()
        if not text:
            raise EmptyTranscriptError("empty transcript")
        return text

    async def synthesize(self, text: str, voice: str | None = None, **kwargs) -> bytes:
        """Synthesize speech using Xunfei TTS."""
        voice = voice or self.default_voice

        # Extract optional parameters
        speed = kwargs.get("speed", 50)
        volume = kwargs.get("volume", 50)
        pitch = kwargs.get("pitch", 50)

        return await self.tts.synthesize(text, voice, speed, volume, pitch)


class SpeechServiceFactory:
    """Factory for creating speech service instances."""

    @staticmethod
    def create(provider: SpeechProvider, **config) -> SpeechServiceInterface:
        """
        Create a speech service instance based on provider.

        Args:
            provider: Speech service provider (mimo/xunfei)
            **config: Provider-specific configuration

        Returns:
            SpeechServiceInterface implementation

        Example:
            # Mimo
            service = SpeechServiceFactory.create(
                SpeechProvider.MIMO,
                api_key="xxx",
                base_url="https://api.mimo.ai",
                asr_model="whisper-1",
                tts_model="tts-1",
                tts_voice="alloy"
            )

            # Xunfei
            service = SpeechServiceFactory.create(
                SpeechProvider.XUNFEI,
                app_id="xxx",
                api_key="xxx",
                api_secret="xxx",
                default_voice="xiaoyan"
            )
        """
        if provider == SpeechProvider.MIMO:
            return MimoSpeechService(
                api_key=config["api_key"],
                base_url=config["base_url"],
                asr_model=config.get("asr_model"),
                tts_model=config.get("tts_model"),
                tts_voice=config.get("tts_voice"),
            )
        elif provider == SpeechProvider.XUNFEI:
            return XunfeiSpeechService(
                app_id=config["app_id"],
                api_key=config["api_key"],
                api_secret=config["api_secret"],
                default_voice=config.get("default_voice", "xiaoyan"),
            )
        else:
            raise ValueError(f"Unknown speech provider: {provider}")
