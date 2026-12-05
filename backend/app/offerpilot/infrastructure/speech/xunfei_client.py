"""Xunfei (iFlytek) speech services - ASR and TTS implementation."""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
from datetime import datetime
from urllib.parse import urlencode, urlparse

import websockets

from app.offerpilot.privacy import assert_private_transport

_PRIVATE_LOGGER = logging.Logger("offerpilot.speech.transport", level=logging.CRITICAL + 1)
_PRIVATE_LOGGER.propagate = False


class XunfeiProviderRejectedError(Exception):
    """Safe provider rejection classified from a structured Xunfei code."""

    def __init__(self, code: int, *, configuration: bool) -> None:
        super().__init__("speech provider rejected the request")
        self.code = code
        self.configuration = configuration


class XunfeiProviderUnavailableError(Exception):
    """Safe transport/unavailability failure from the Xunfei client."""


class XunfeiInvalidResponseError(Exception):
    """Safe malformed Xunfei response failure."""


_XUNFEI_CONFIGURATION_CODES = {
    10005,
    10105,
    10106,
    10107,
    10110,
    11200,
    11201,
}


def _parse_asr_response(response: str) -> dict:
    try:
        result = json.loads(response)
    except (TypeError, ValueError):
        raise XunfeiInvalidResponseError("speech provider returned an invalid response") from None
    if not isinstance(result, dict) or not isinstance(result.get("code"), int):
        raise XunfeiInvalidResponseError("speech provider returned an invalid response")
    code = result["code"]
    if code != 0:
        raise XunfeiProviderRejectedError(
            code,
            configuration=code in _XUNFEI_CONFIGURATION_CODES,
        )
    data = result.get("data", {})
    if not isinstance(data, dict):
        raise XunfeiInvalidResponseError("speech provider returned an invalid response")
    return data


def _append_asr_words(data: dict, result_text: list[str]) -> None:
    provider_result = data.get("result")
    if provider_result is None:
        return
    if not isinstance(provider_result, dict) or not isinstance(provider_result.get("ws"), list):
        raise XunfeiInvalidResponseError("speech provider returned an invalid response")
    for ws_item in provider_result["ws"]:
        if not isinstance(ws_item, dict) or not isinstance(ws_item.get("cw", []), list):
            raise XunfeiInvalidResponseError("speech provider returned an invalid response")
        for candidate in ws_item.get("cw", []):
            if not isinstance(candidate, dict) or not isinstance(candidate.get("w"), str):
                raise XunfeiInvalidResponseError("speech provider returned an invalid response")
            result_text.append(candidate["w"])


class XunfeiConfig:
    """Xunfei API configuration."""

    def __init__(self, app_id: str, api_key: str, api_secret: str):
        self.app_id = app_id
        self.api_key = api_key
        self.api_secret = api_secret


class XunfeiASR:
    """
    Xunfei ASR (Automatic Speech Recognition) service.
    讯飞语音识别服务
    """

    def __init__(self, config: XunfeiConfig):
        self.config = config
        self.ws_url = "wss://iat-api.xfyun.cn/v2/iat"

    def _generate_signature(self) -> str:
        """Generate authentication signature for WebSocket."""
        # Parse URL
        parsed = urlparse(self.ws_url)
        host = parsed.netloc
        path = parsed.path

        # Generate RFC1123 format timestamp
        now = datetime.utcnow()
        date = now.strftime("%a, %d %b %Y %H:%M:%S GMT")

        # Build signature string
        signature_origin = f"host: {host}\ndate: {date}\nGET {path} HTTP/1.1"

        # Calculate HMAC-SHA256
        signature_sha = hmac.new(
            self.config.api_secret.encode("utf-8"),
            signature_origin.encode("utf-8"),
            hashlib.sha256,
        ).digest()

        signature = base64.b64encode(signature_sha).decode("utf-8")

        # Build authorization header
        authorization_origin = f'api_key="{self.config.api_key}", algorithm="hmac-sha256", headers="host date request-line", signature="{signature}"'

        authorization = base64.b64encode(authorization_origin.encode("utf-8")).decode("utf-8")

        # Build complete URL with auth params
        params = {"authorization": authorization, "date": date, "host": host}

        return f"{self.ws_url}?{urlencode(params)}"

    async def transcribe(
        self,
        audio_data: bytes,
        format: str = "audio/L16;rate=16000",
        language: str = "zh_cn",
    ) -> str:
        """
        Transcribe audio to text.

        Args:
            audio_data: Audio file bytes (PCM/WAV format)
            format: Audio format (default: 16k PCM)
            language: Language code (zh_cn, en_us)

        Returns:
            Transcribed text
        """
        url = self._generate_signature()
        result_text = []
        terminal = False
        assert_private_transport()

        async with websockets.connect(url, logger=_PRIVATE_LOGGER) as ws:
            # Send handshake parameters
            params = {
                "common": {"app_id": self.config.app_id},
                "business": {
                    "language": language,
                    "domain": "iat",
                    "accent": "mandarin",
                    "vad_eos": 5000,
                    "dwa": "wpgs",
                },
                "data": {
                    "status": 0,
                    "format": format,
                    "encoding": "raw",
                    "audio": "",
                },
            }

            await ws.send(json.dumps(params))

            # Send audio data in chunks
            chunk_size = 1280  # 40ms audio at 16kHz
            for i in range(0, len(audio_data), chunk_size):
                chunk = audio_data[i : i + chunk_size]
                status = 1 if i + chunk_size < len(audio_data) else 2  # 1=continue, 2=end

                frame = {
                    "data": {
                        "status": status,
                        "format": format,
                        "encoding": "raw",
                        "audio": base64.b64encode(chunk).decode("utf-8"),
                    }
                }

                await ws.send(json.dumps(frame))

                # Receive results
                try:
                    response = await asyncio.wait_for(ws.recv(), timeout=1.0)
                    data = _parse_asr_response(response)
                    _append_asr_words(data, result_text)
                    if data.get("status") == 2:
                        terminal = True
                        break

                except TimeoutError:
                    pass

            # Wait for final result
            while not terminal:
                try:
                    response = await asyncio.wait_for(ws.recv(), timeout=5.0)
                    data = _parse_asr_response(response)
                    _append_asr_words(data, result_text)

                    if data.get("status") == 2:
                        terminal = True
                        break

                except TimeoutError:
                    raise XunfeiProviderUnavailableError("speech provider response incomplete") from None

        return "".join(result_text)


class XunfeiTTS:
    """
    Xunfei TTS (Text-to-Speech) service.
    讯飞语音合成服务
    """

    def __init__(self, config: XunfeiConfig):
        self.config = config
        self.ws_url = "wss://tts-api.xfyun.cn/v2/tts"

    def _generate_signature(self) -> str:
        """Generate authentication signature for WebSocket."""
        # Parse URL
        parsed = urlparse(self.ws_url)
        host = parsed.netloc
        path = parsed.path

        # Generate RFC1123 format timestamp
        now = datetime.utcnow()
        date = now.strftime("%a, %d %b %Y %H:%M:%S GMT")

        # Build signature string
        signature_origin = f"host: {host}\ndate: {date}\nGET {path} HTTP/1.1"

        # Calculate HMAC-SHA256
        signature_sha = hmac.new(
            self.config.api_secret.encode("utf-8"),
            signature_origin.encode("utf-8"),
            hashlib.sha256,
        ).digest()

        signature = base64.b64encode(signature_sha).decode("utf-8")

        # Build authorization header
        authorization_origin = f'api_key="{self.config.api_key}", algorithm="hmac-sha256", headers="host date request-line", signature="{signature}"'

        authorization = base64.b64encode(authorization_origin.encode("utf-8")).decode("utf-8")

        # Build complete URL with auth params
        params = {"authorization": authorization, "date": date, "host": host}

        return f"{self.ws_url}?{urlencode(params)}"

    async def synthesize(
        self,
        text: str,
        voice: str = "xiaoyan",
        speed: int = 50,
        volume: int = 50,
        pitch: int = 50,
    ) -> bytes:
        """
        Synthesize text to speech.

        Args:
            text: Text to synthesize
            voice: Voice name (xiaoyan, aisjiuxu, etc.)
            speed: Speech speed (0-100)
            volume: Volume (0-100)
            pitch: Pitch (0-100)

        Returns:
            Audio data (PCM format)
        """
        url = self._generate_signature()
        audio_chunks = []
        assert_private_transport()

        async with websockets.connect(url, logger=_PRIVATE_LOGGER) as ws:
            # Send synthesis request
            params = {
                "common": {"app_id": self.config.app_id},
                "business": {
                    "aue": "raw",  # PCM format
                    "auf": "audio/L16;rate=16000",
                    "vcn": voice,
                    "speed": speed,
                    "volume": volume,
                    "pitch": pitch,
                    "tte": "utf8",
                },
                "data": {
                    "status": 2,  # 2=once
                    "text": base64.b64encode(text.encode("utf-8")).decode("utf-8"),
                },
            }

            await ws.send(json.dumps(params))

            # Receive audio chunks
            while True:
                try:
                    response = await asyncio.wait_for(ws.recv(), timeout=10.0)
                    data = _parse_asr_response(response)
                    if data.get("audio"):
                        try:
                            audio_chunk = base64.b64decode(data["audio"], validate=True)
                        except (ValueError, TypeError):
                            raise XunfeiInvalidResponseError("speech provider returned an invalid response") from None
                        audio_chunks.append(audio_chunk)

                    # Check if complete
                    if data.get("status") == 2:
                        break

                except TimeoutError:
                    raise XunfeiProviderUnavailableError("speech provider response incomplete") from None

        return b"".join(audio_chunks)
