from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-flash-latest").strip()
    public_host: str = os.getenv("PUBLIC_HOST", "").strip()
    twilio_account_sid: str = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    twilio_auth_token: str = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    twilio_phone_number: str = os.getenv("TWILIO_PHONE_NUMBER", "").strip()
    validate_twilio_signature: bool = os.getenv("VALIDATE_TWILIO_SIGNATURE", "false").lower() == "true"
    tts_provider: str = os.getenv("CONVERSATION_RELAY_TTS_PROVIDER", "ElevenLabs").strip()
    tts_voice: str = os.getenv("CONVERSATION_RELAY_VOICE", "UgBBYS2sOqTuMpoF3BR0-v4").strip()
    language: str = os.getenv("CONVERSATION_RELAY_LANGUAGE", "en-US").strip()
    transcription_provider: str = os.getenv("CONVERSATION_RELAY_TRANSCRIPTION_PROVIDER", "Deepgram").strip()
    catalog_path: Path = Path(
        os.getenv(
            "HACKATHON_CATALOG_PATH",
            str(Path(__file__).resolve().parents[2] / "data" / "hackathons.json"),
        )
    )

    @property
    def has_gemini(self) -> bool:
        return bool(self.gemini_api_key)

    @property
    def has_twilio(self) -> bool:
        return bool(self.twilio_account_sid and self.twilio_auth_token and self.twilio_phone_number)


def get_settings() -> Settings:
    return Settings()
