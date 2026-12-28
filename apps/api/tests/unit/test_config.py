from __future__ import annotations

import pytest
from pydantic import ValidationError

from support_assistant.config import Settings


def make(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg, arg-type]


def test_defaults_are_safe_and_offline() -> None:
    settings = make()
    assert settings.llm_provider == "heuristic"
    assert settings.embedding_provider == "hashing"
    assert settings.llm_model == "gemini-3.5-flash"
    assert not settings.is_production


def test_gemini_provider_requires_api_key() -> None:
    with pytest.raises(ValidationError, match="GEMINI_API_KEY"):
        make(llm_provider="gemini")


def test_gemini_provider_with_key_is_valid() -> None:
    assert make(llm_provider="gemini", gemini_api_key="not-a-real-key").llm_provider == "gemini"


def test_memory_storage_rejected_in_production() -> None:
    with pytest.raises(ValidationError, match="production"):
        make(app_env="production", storage_backend="memory")


def test_environment_variables_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    assert make().log_level == "DEBUG"
