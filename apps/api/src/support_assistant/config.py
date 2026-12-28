"""Typed, validated application settings (12-factor: everything comes from the environment)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

SCHEMA_EMBEDDING_DIM = 768  # vector(768) in migration 0002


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
    embedding_dim: int = Field(default=SCHEMA_EMBEDDING_DIM, ge=64, le=2000)

    company_name: str = "Lumio Home"
    llm_temperature: float = Field(default=0.2, ge=0.0, le=1.0)
    llm_max_output_tokens: int = Field(default=1024, ge=64, le=8192)
    agent_max_steps: int = Field(default=4, ge=1, le=8)

    retrieval_candidates: int = Field(default=20, ge=1, le=100)
    retrieval_rerank_pool: int = Field(default=12, ge=1, le=50)
    retrieval_top_k: int = Field(default=5, ge=1, le=20)
    retrieval_min_relevance: float = Field(default=0.35, ge=0.0, le=1.0)
    max_upload_mb: int = Field(default=25, ge=1, le=200)

    # Web session security
    allowed_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    session_cookie_name: str = "support_session"
    session_idle_minutes: int = Field(default=30, ge=1, le=1440)
    session_lifetime_hours: int = Field(default=8, ge=1, le=168)
    max_failed_logins: int = Field(default=5, ge=3, le=20)
    lockout_minutes: int = Field(default=15, ge=1, le=1440)
    chat_rate_limit_per_minute: int = Field(default=20, ge=1, le=600)

    # Rollout
    rollout_percent: int = Field(default=100, ge=0, le=100)
    shadow_drafts: bool = True

    # Operations
    trusted_proxies: list[str] = []  # peers allowed to set X-Forwarded-For (IPs or CIDRs)
    metrics_token: str = ""  # Bearer token for /metrics; empty disables the endpoint

    # Escalation
    large_refund_threshold_usd: int = Field(default=200, ge=1)
    support_timezone: str = "America/New_York"
    support_open_hour: int = Field(default=8, ge=0, le=23)
    support_close_hour: int = Field(default=20, ge=1, le=24)

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def cookie_secure(self) -> bool:
        """Cookies are Secure-only outside local development."""
        return self.app_env != "development"

    @model_validator(mode="after")
    def _validate_combination(self) -> Self:
        needs_key = "gemini" in (self.llm_provider, self.embedding_provider)
        if needs_key and self.gemini_api_key is None:
            raise ValueError("GEMINI_API_KEY is required when a Gemini provider is selected")
        if self.is_production and self.storage_backend == "memory":
            raise ValueError("STORAGE_BACKEND=memory is not allowed in production")
        if self.is_production and any(
            o.startswith("http://") or o == "*" for o in self.allowed_origins
        ):
            raise ValueError("ALLOWED_ORIGINS must be https origins in production")
        if self.storage_backend == "postgres" and self.embedding_dim != SCHEMA_EMBEDDING_DIM:
            raise ValueError(
                f"EMBEDDING_DIM must be {SCHEMA_EMBEDDING_DIM} to match the database schema; "
                "changing it needs a migration and re-embedding"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
