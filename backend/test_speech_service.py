"""Test script for speech services (Mimo/Xunfei)."""

import asyncio
import sys
from pathlib import Path

# Add backend to path
backend_dir = Path(__file__).parent
sys.path.insert(0, str(backend_dir))

from app.offerpilot.config.settings import get_settings
from app.offerpilot.infrastructure.speech.speech_service import (
    SpeechProvider,
    SpeechServiceFactory,
)


async def test_speech_service():
    """Test speech service (ASR and TTS)."""
    print("=" * 60)
    print("OfferPilot Speech Service Test")
    print("=" * 60)
    print()

    settings = get_settings()

    # Determine provider
    provider = settings.offerpilot_speech_provider
    print(f"Speech Provider: {provider}")
    print()

    # Create service
    try:
        if provider == "xunfei":
            if not all([
                settings.xunfei_app_id,
                settings.xunfei_api_key,
                settings.xunfei_api_secret,
            ]):
                print("❌ Xunfei credentials not configured")
                print("   Please set XUNFEI_APP_ID, XUNFEI_API_KEY, XUNFEI_API_SECRET")
                return

            service = SpeechServiceFactory.create(
                SpeechProvider.XUNFEI,
                app_id=settings.xunfei_app_id,
                api_key=settings.xunfei_api_key,
                api_secret=settings.xunfei_api_secret,
                default_voice=settings.xunfei_tts_voice,
            )
            print("✓ Xunfei service initialized")
        else:
            if not settings.mimo_api_key:
                print("⚠️  Mimo API key not configured, using stub")
                print("   TTS/ASR will not work without real credentials")
                return

            service = SpeechServiceFactory.create(
                SpeechProvider.MIMO,
                api_key=settings.mimo_api_key,
                base_url=settings.mimo_base_url,
                asr_model=settings.mimo_asr_model,
                tts_model=settings.mimo_tts_model,
                tts_voice=settings.mimo_tts_voice,
            )
            print("✓ Mimo service initialized")

    except Exception as e:
        print(f"❌ Service initialization failed: {e}")
        return

    # Test TTS
    print()
    print("--- Test 1: Text-to-Speech (TTS) ---")
    test_text = "你好，这是 OfferPilot 语音测试。"
    print(f"Input text: {test_text}")

    try:
        audio_data = await service.synthesize(test_text)
        output_file = f"test_tts_{provider}.wav"

        with open(output_file, "wb") as f:
            f.write(audio_data)

        print(f"✓ TTS success")
        print(f"  Audio size: {len(audio_data)} bytes")
        print(f"  Output file: {output_file}")

    except Exception as e:
        print(f"❌ TTS failed: {e}")

    # Test ASR (only if TTS succeeded and we have audio)
    print()
    print("--- Test 2: Automatic Speech Recognition (ASR) ---")

    try:
        # Use generated audio for ASR test
        with open(output_file, "rb") as f:
            audio_data = f.read()

        print(f"Input audio: {output_file} ({len(audio_data)} bytes)")

        transcribed_text = await service.transcribe(audio_data, format="audio/wav", language="zh")

        print(f"✓ ASR success")
        print(f"  Transcribed: {transcribed_text}")

        # Check similarity
        if test_text in transcribed_text or transcribed_text in test_text:
            print(f"  ✓ Text matches!")
        else:
            print(f"  ⚠️  Text differs from original")

    except Exception as e:
        print(f"❌ ASR failed: {e}")
        print(f"   This is expected if using mock/stub service")

    print()
    print("=" * 60)
    print("Test completed")
    print("=" * 60)


async def test_provider_info():
    """Test provider information."""
    print()
    print("--- Provider Information ---")

    settings = get_settings()

    mimo_configured = bool(settings.mimo_api_key)
    xunfei_configured = all([
        settings.xunfei_app_id,
        settings.xunfei_api_key,
        settings.xunfei_api_secret,
    ])

    print(f"Current provider: {settings.offerpilot_speech_provider}")
    print()
    print(f"Mimo:")
    print(f"  Configured: {mimo_configured}")
    if mimo_configured:
        print(f"  ASR Model: {settings.mimo_asr_model}")
        print(f"  TTS Model: {settings.mimo_tts_model}")
        print(f"  TTS Voice: {settings.mimo_tts_voice}")
    print()
    print(f"Xunfei:")
    print(f"  Configured: {xunfei_configured}")
    if xunfei_configured:
        print(f"  App ID: {settings.xunfei_app_id[:8]}...")
        print(f"  TTS Voice: {settings.xunfei_tts_voice}")
    print()


if __name__ == "__main__":
    asyncio.run(test_provider_info())
    asyncio.run(test_speech_service())
