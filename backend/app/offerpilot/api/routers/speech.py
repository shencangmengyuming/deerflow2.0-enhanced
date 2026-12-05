"""Go-compatible speech routes with bounded, privacy-safe failures."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from app.offerpilot.api.dependencies import OfferPilotServices, get_services
from app.offerpilot.api.errors import APIError, StrictRequestModel, read_body, read_json
from app.offerpilot.infrastructure.speech.speech_service import (
    EmptyTranscriptError,
    InvalidSpeechResponseError,
    ProviderRejectedError,
    ProviderUnavailableError,
    UnsupportedAudioError,
)

router = APIRouter()


class TTSRequest(StrictRequestModel):
    """Strict public TTS input shared with the existing frontend."""

    text: str
    voice: str = ""
    format: str = ""


def _legacy_error(
    request: Request,
    status: int,
    message: str,
    *,
    retryable: bool | None = None,
    code: str,
) -> JSONResponse:
    request.state.error_code = code
    content: dict[str, object] = {"error": message}
    if retryable is not None:
        content["retryable"] = retryable
    response = JSONResponse(status_code=status, content=content)
    response.headers["Cache-Control"] = "no-store"
    return response


async def _legacy_body(request: Request, limit: int) -> bytes | JSONResponse:
    try:
        return await read_body(request, limit)
    except APIError as error:
        return _legacy_error(request, error.status_code, error.message, code=error.code)


async def _legacy_json(request: Request, limit: int) -> TTSRequest | JSONResponse:
    try:
        return await read_json(request, TTSRequest, limit)
    except APIError as error:
        message = error.message if error.code == "body_too_large" else "Invalid JSON"
        return _legacy_error(request, error.status_code, message, code=error.code)


@router.post("/transcribe")
async def transcribe_audio(
    request: Request,
    services: OfferPilotServices = Depends(get_services),
):
    """Transcribe a bounded raw audio request body."""
    speech_service = services.speech_service
    if speech_service is None:
        return _legacy_error(
            request,
            503,
            "语音识别服务尚未配置，请联系管理员",
            retryable=False,
            code="speech_unavailable",
        )

    settings = services.settings
    limit = settings.offerpilot_max_audio_bytes if settings is not None else 25 << 20
    audio_data = await _legacy_body(request, limit)
    if isinstance(audio_data, JSONResponse):
        return audio_data
    if not audio_data:
        return _legacy_error(request, 400, "audio body is required", code="audio_required")

    content_type = request.headers.get("content-type")
    filename = request.headers.get("x-file-name")
    try:
        text = await speech_service.transcribe(
            audio_data,
            format=content_type,
            language="auto",
            filename=filename,
        )
    except UnsupportedAudioError:
        return _legacy_error(
            request,
            415,
            "当前录音格式无法识别，请重新录制",
            retryable=False,
            code="unsupported_audio",
        )
    except EmptyTranscriptError:
        return _legacy_error(
            request,
            422,
            "未识别到有效语音，请重新录制",
            retryable=False,
            code="empty_transcript",
        )
    except ProviderRejectedError as error:
        if error.status_code in {401, 403}:
            return _legacy_error(
                request,
                503,
                "语音识别服务配置异常，请联系管理员",
                retryable=False,
                code="speech_configuration_error",
            )
        return _legacy_error(
            request,
            422,
            "录音无法被语音服务处理，请重新录制",
            retryable=False,
            code="audio_rejected",
        )
    except ProviderUnavailableError:
        return _legacy_error(
            request,
            503,
            "语音识别服务暂时不可用，请重试",
            retryable=True,
            code="speech_unavailable",
        )
    except InvalidSpeechResponseError:
        return _legacy_error(
            request,
            502,
            "语音识别服务响应异常，请重试",
            retryable=True,
            code="invalid_speech_response",
        )
    except Exception:
        return _legacy_error(
            request,
            502,
            "语音识别服务暂时不可用，请重试",
            retryable=True,
            code="transcription_error",
        )
    return {"text": text}


@router.post("/tts")
async def text_to_speech(
    request: Request,
    services: OfferPilotServices = Depends(get_services),
):
    """Synthesize bounded text using the configured speech service."""
    speech_service = services.speech_service
    if speech_service is None:
        return _legacy_error(
            request,
            503,
            "Speech model is not configured",
            code="speech_unavailable",
        )

    settings = services.settings
    json_limit = settings.offerpilot_max_json_bytes if settings is not None else 256 << 10
    input_data = await _legacy_json(request, json_limit)
    if isinstance(input_data, JSONResponse):
        return input_data

    if not input_data.text.strip():
        return _legacy_error(request, 400, "text is required", code="validation")
    text_limit = settings.offerpilot_max_tts_text_chars if settings is not None else 5000
    if len(input_data.text) > text_limit:
        return _legacy_error(
            request,
            413,
            f"text exceeds {text_limit} characters",
            code="body_too_large",
        )
    output_format = input_data.format.lower() or "wav"
    if output_format not in {"wav", "mp3"}:
        return _legacy_error(
            request,
            502,
            "Speech synthesis failed",
            code="synthesis_error",
        )
    if settings and settings.offerpilot_speech_provider == "xunfei" and output_format != "wav":
        return _legacy_error(
            request,
            502,
            "Speech synthesis failed",
            code="synthesis_error",
        )

    try:
        audio_data = await speech_service.synthesize(
            input_data.text,
            input_data.voice or None,
            format=output_format,
        )
    except Exception:
        return _legacy_error(
            request,
            502,
            "Speech synthesis failed",
            code="synthesis_error",
        )

    content_type = "audio/wav" if output_format == "wav" else "audio/mpeg"
    return Response(
        content=audio_data,
        media_type=content_type,
        headers={"Cache-Control": "no-store"},
    )


@router.get("/speech/providers")
async def list_speech_providers(
    services: OfferPilotServices = Depends(get_services),
):
    """Report real provider credential availability without exposing secrets."""
    settings = services.settings
    if settings is None:
        return {
            "current": "",
            "providers": {
                "mimo": {"available": False},
                "xunfei": {"available": False},
            },
        }

    mimo_available = bool(settings.mimo_api_key)
    xunfei_available = bool(settings.xunfei_app_id and settings.xunfei_api_key and settings.xunfei_api_secret)
    return {
        "current": settings.offerpilot_speech_provider,
        "providers": {
            "mimo": {
                "available": mimo_available,
                "asr": True,
                "tts": True,
                "models": {
                    "asr": settings.mimo_asr_model,
                    "tts": settings.mimo_tts_model,
                },
            },
            "xunfei": {
                "available": xunfei_available,
                "asr": True,
                "tts": True,
                "voices": ["xiaoyan", "aisjiuxu", "aisjinger", "aisxping"],
            },
        },
    }
