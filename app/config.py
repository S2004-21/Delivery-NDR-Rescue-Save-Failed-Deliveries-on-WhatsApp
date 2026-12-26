"""Application configuration via pydantic-settings."""

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "sqlite:///./ndr_rescue.db"
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: str = ""
    tms_rate_limit_per_minute: int = 25
    tms_timeout_seconds: float = 15.0
    tms_max_retries: int = 3

    anthropic_api_key: str = ""
    llm_model: str = "claude-haiku-4-5"
    max_llm_calls_per_day: int = 500
    usd_inr_rate: float = 85.0
    llm_input_price_per_mtok: float = 1.0
    llm_output_price_per_mtok: float = 5.0

    enable_eval_hooks: bool = False
    console_password: str = "change-me"
    app_secret: str = "dev-insecure-secret-change-me"

    reminder_after_seconds: int = 3600
    poll_interval_seconds: int = 300
    enable_background_loops: bool = True

    brand_config_path: str = "brands/default.yaml"
    log_level: str = "INFO"

    @field_validator("database_url")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if cleaned.lower().startswith("database_url="):
            cleaned = cleaned[len("database_url=") :].strip()
        if cleaned.lower().startswith("psql "):
            cleaned = cleaned[5:].strip()
        if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {"'", '"'}:
            cleaned = cleaned[1:-1].strip()
        if not cleaned:
            return "sqlite:///./ndr_rescue.db"
        if cleaned.startswith("postgres://"):
            return "postgresql+psycopg://" + cleaned[len("postgres://") :]
        if cleaned.startswith("postgresql://") and "+psycopg" not in cleaned:
            return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
        return cleaned

    @property
    def brand_path(self) -> Path:
        return Path(self.brand_config_path)


@lru_cache
def get_settings() -> Settings:
    return Settings()
