from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    redis_url: str
    cors_origins: list[str] = ["http://localhost:3000"]
    anthropic_api_key: str = ""
    llm_model: str = "anthropic/claude-opus-5-5"
    # Writes persona backstories, once per neighbourhood.
    persona_model: str = "anthropic/claude-sonnet-5-5"
    # Turns typed prompts into proposals (fast; called on every Preview and Refine).
    parse_model: str = "anthropic/claude-haiku-5-5"
    # Every persona reaction, one model for everyone (called in parallel).
    reaction_model: str = "anthropic/claude-sonnet-5-5"
    # Talking with personas: ElevenLabs speech-to-text and text-to-speech.
    elevenlabs_api_key: str = ""
    stt_model: str = "scribe_v2_realtime"
    tts_model: str = "eleven_flash_v2_5"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
