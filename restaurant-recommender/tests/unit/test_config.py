from typing import Any

import pytest
from pydantic import ValidationError

from app.config import GROQ_BASE_URL, PROJECT_ROOT, Settings


@pytest.fixture(autouse=True)
def _clear_settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    for vercel_var in ("VERCEL", "VERCEL_URL", "VERCEL_PROJECT_PRODUCTION_URL"):
        monkeypatch.delenv(vercel_var, raising=False)


def make_settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_defaults_load_without_env_file() -> None:
    settings = make_settings()

    assert settings.llm_provider == "groq"
    assert settings.llm_model == "openai/gpt-oss-120b"
    assert settings.llm_base_url == GROQ_BASE_URL
    assert settings.llm_max_tokens == 4096
    assert settings.llm_reasoning_effort is None
    assert settings.candidate_pool_size == 20
    assert settings.llm_api_key is None
    assert not settings.llm_enabled


def test_explicit_base_url_overrides_provider_default() -> None:
    settings = make_settings(llm_base_url="https://proxy.example.com/v1")

    assert settings.llm_base_url == "https://proxy.example.com/v1"


@pytest.mark.parametrize(
    ("provider", "expected"),
    [
        ("openai", None),
        ("ollama", "http://localhost:11434/v1"),
        ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/"),
    ],
)
def test_other_providers_get_their_default_base_url(provider: str, expected: str | None) -> None:
    assert make_settings(llm_provider=provider).llm_base_url == expected


def test_relative_data_paths_resolve_against_project_root() -> None:
    settings = make_settings(data_path="data/processed/x.parquet")

    assert settings.data_path == PROJECT_ROOT / "data" / "processed" / "x.parquet"


def test_api_key_is_masked_in_repr() -> None:  # EC-CFG-08
    settings = make_settings(llm_api_key="sk-secret-value")

    assert "sk-secret-value" not in repr(settings)
    assert "sk-secret-value" not in str(settings.model_dump())
    assert settings.llm_enabled


def test_empty_env_values_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:  # EC-CFG-01
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("LLM_BASE_URL", "")

    settings = make_settings()

    assert settings.llm_api_key is None
    assert settings.llm_base_url == GROQ_BASE_URL


def test_ollama_is_enabled_without_key() -> None:
    assert make_settings(llm_provider="ollama").llm_enabled


def test_log_level_is_case_insensitive() -> None:
    assert make_settings(log_level="debug").log_level == "DEBUG"


def test_reasoning_effort_is_case_insensitive() -> None:
    assert make_settings(llm_reasoning_effort="LOW").llm_reasoning_effort == "low"


@pytest.mark.parametrize(
    "overrides",
    [
        {"budget_low_max": 1200, "budget_medium_max": 1200},
        {"budget_low_max": 1500, "budget_medium_max": 1200},
        {"score_weight_rating": 0, "score_weight_popularity": 0, "score_weight_preferences": 0},
        {"score_weight_rating": -0.1},
        {"candidate_pool_size": 0},
        {"llm_timeout_seconds": -1},
        {"llm_total_timeout_seconds": 0},
        {"llm_max_tokens": 0},
        {"llm_reasoning_effort": "extreme"},
        {"llm_provider": "unknown"},  # EC-CFG-05
    ],
)
def test_invalid_settings_are_rejected(overrides: dict[str, Any]) -> None:  # EC-CFG-04
    with pytest.raises(ValidationError):
        make_settings(**overrides)


def test_vercel_env_applies_serverless_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_URL", "platepick-preview.vercel.app")
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "platepick.vercel.app")

    settings = make_settings()

    assert settings.llm_timeout_seconds == 15.0
    assert settings.llm_total_timeout_seconds == 25.0
    assert settings.llm_max_retries == 1
    assert settings.cors_origins == [
        "https://platepick.vercel.app",
        "https://platepick-preview.vercel.app",
    ]

    explicit = make_settings(llm_timeout_seconds=10.0, cors_origins=["https://custom.example.com"])
    assert explicit.llm_timeout_seconds == 10.0
    assert explicit.cors_origins == ["https://custom.example.com"]


def test_cors_origins_accepts_comma_separated_or_json_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "https://platepick.vercel.app, http://localhost:8501")
    assert make_settings().cors_origins == [
        "https://platepick.vercel.app",
        "http://localhost:8501",
    ]

    monkeypatch.setenv("CORS_ORIGINS", '["https://only.vercel.app"]')
    assert make_settings().cors_origins == ["https://only.vercel.app"]


