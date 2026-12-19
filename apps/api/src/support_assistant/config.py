"""Typed, validated application settings (12-factor: everything comes from the environment)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All runtime configuration. Instantiation fails fast when the combination is unsafe."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_json: bool = False

    database_url: str = "postgresql+psycopg://support:support@localhost:5434/support_assistant"
    storage_backend: Literal["postgres", "memory"] = "postgres"

    llm_provider: Literal["gemini", "heuristic"] = "heuristic"
    llm_model: str = "gemini-3.5-flash"
    gemini_api_key: SecretStr | None = None

    embedding_provider: Literal["gemini", "hashing"] = "hashing"
    embedding_model: str = "gemini-embedding-001"
    embedding_dim: int = Field(default=768, ge=64, le=2000)

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @model_validator(mode="after")
    def _validate_combination(self) -> Self:
        needs_key = "gemini" in (self.llm_provider, self.embedding_provider)
        if needs_key and self.gemini_api_key is None:
            raise ValueError("GEMINI_API_KEY is required when a Gemini provider is selected")
        if self.is_production and self.storage_backend == "memory":
            raise ValueError("STORAGE_BACKEND=memory is not allowed in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
