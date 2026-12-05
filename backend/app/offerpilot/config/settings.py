"""OfferPilot configuration settings."""

from pydantic import Field
from pydantic_settings import BaseSettings


class OfferPilotSettings(BaseSettings):
    """OfferPilot application settings."""

    # Server
    offerpilot_host: str = "0.0.0.0"
    offerpilot_port: int = 8081
    offerpilot_api_key: str = ""
    offerpilot_require_auth: bool = False

    # Database
    offerpilot_db_path: str = "data/offerpilot.db"

    # Legacy provider label; model_gateway resolves providers only in config.yaml.
    offerpilot_model_provider: str = "deerflow"  # "deerflow" | "openai"
    offerpilot_default_model: str = Field(default="gpt-4", min_length=1, description="DeerFlow config.yaml model alias")
    offerpilot_model_max_concurrent: int = Field(default=1, ge=1)

    # Speech Service Provider
    offerpilot_speech_provider: str = "mimo"  # "mimo" | "xunfei"

    # Mimo Speech (default)
    mimo_api_key: str = ""
    mimo_base_url: str = "https://api.xiaomimimo.com/v1"
    mimo_asr_model: str = "mimo-v2.5-asr"
    mimo_asr_language: str = "auto"
    mimo_tts_model: str = "mimo-v2.5-tts"
    mimo_tts_voice: str = "mimo_default"

    # Xunfei Speech (iFlytek)
    xunfei_app_id: str = ""
    xunfei_api_key: str = ""
    xunfei_api_secret: str = ""
    xunfei_tts_voice: str = "xiaoyan"  # xiaoyan, aisjiuxu, etc.

    # Limits
    offerpilot_max_json_bytes: int = 256 * 1024
    offerpilot_max_message_chars: int = Field(default=20000, ge=1)
    offerpilot_max_interview_bytes: int = 2 * 1024 * 1024
    offerpilot_max_resume_diagnosis_bytes: int = Field(default=12 << 20, ge=1)
    offerpilot_max_audio_bytes: int = 25 * 1024 * 1024
    offerpilot_max_tts_text_chars: int = Field(default=5000, ge=1)
    offerpilot_interview_timeout: int = 300  # seconds

    # CORS
    offerpilot_allowed_origins: list[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


_settings: OfferPilotSettings | None = None


def get_settings() -> OfferPilotSettings:
    """Get cached settings instance."""
    global _settings
    if _settings is None:
        _settings = OfferPilotSettings()
    return _settings
