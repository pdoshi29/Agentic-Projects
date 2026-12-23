import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent

LLMProvider = Literal["openai", "groq", "ollama", "gemini"]
ReasoningEffort = Literal["low", "medium", "high"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

GROQ_BASE_URL = "https://api.groq.com/openai/v1"

# Used when LLM_BASE_URL is not set; `None` means the SDK's own default (api.openai.com).
DEFAULT_BASE_URLS: dict[str, str | None] = {
    "openai": None,
    "groq": GROQ_BASE_URL,
    "ollama": "http://localhost:11434/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    llm_provider: LLMProvider = "groq"
    llm_model: str = "openai/gpt-oss-120b"
    llm_api_key: SecretStr | None = None
    llm_base_url: str | None = None
    llm_temperature: float = Field(0.3, ge=0.0, le=2.0)
    llm_timeout_seconds: float = Field(20.0, gt=0)
    llm_total_timeout_seconds: float = Field(30.0, gt=0)
    llm_max_retries: int = Field(2, ge=0, le=5)
    # Reasoning models (e.g. openai/gpt-oss-120b) count reasoning + JSON output together.
    llm_max_tokens: int = Field(4096, gt=0, le=65536)
    llm_reasoning_effort: ReasoningEffort | None = None

    data_path: Path = Path("data/processed/restaurants.parquet")
    metadata_path: Path = Path("data/processed/metadata.json")

    candidate_pool_size: int = Field(20, gt=0, le=100)
    budget_low_max: int = Field(500, gt=0)
    budget_medium_max: int = Field(1200, gt=0)
    score_weight_rating: float = Field(0.5, ge=0.0)
    score_weight_popularity: float = Field(0.3, ge=0.0)
    score_weight_preferences: float = Field(0.2, ge=0.0)

    cache_ttl_seconds: int = Field(3600, ge=0)
    cache_max_entries: int = Field(1024, gt=0)

    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:8501"]
    log_level: LogLevel = "INFO"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: object) -> object:
        if isinstance(value, str):
            raw = value.strip()
            if raw.startswith("["):
                return json.loads(raw)
            return [origin.strip() for origin in raw.split(",") if origin.strip()]
        return value

    @field_validator("data_path", "metadata_path")
    @classmethod
    def _resolve_against_project_root(cls, value: Path) -> Path:
        return value if value.is_absolute() else PROJECT_ROOT / value

    @field_validator("log_level", mode="before")
    @classmethod
    def _uppercase_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("llm_reasoning_effort", mode="before")
    @classmethod
    def _lowercase_reasoning_effort(cls, value: object) -> object:
        return value.lower() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _check_consistency(self) -> "Settings":
        if self.budget_low_max >= self.budget_medium_max:
            raise ValueError("BUDGET_LOW_MAX must be less than BUDGET_MEDIUM_MAX")
        weights = (
            self.score_weight_rating,
            self.score_weight_popularity,
            self.score_weight_preferences,
        )
        if sum(weights) <= 0:
            raise ValueError("At least one SCORE_WEIGHT_* value must be greater than 0")
        if "data_path" not in self.model_fields_set and not self.data_path.exists():
            bundled_data = PROJECT_ROOT / "app" / "data" / "processed" / "restaurants.parquet"
            if bundled_data.exists():
                self.data_path = bundled_data
        if "metadata_path" not in self.model_fields_set and not self.metadata_path.exists():
            bundled_meta = PROJECT_ROOT / "app" / "data" / "processed" / "metadata.json"
            if bundled_meta.exists():
                self.metadata_path = bundled_meta
        if self.llm_base_url is None:
            self.llm_base_url = DEFAULT_BASE_URLS[self.llm_provider]
        if os.getenv("VERCEL"):
            if "llm_timeout_seconds" not in self.model_fields_set:
                self.llm_timeout_seconds = 15.0
            if "llm_total_timeout_seconds" not in self.model_fields_set:
                self.llm_total_timeout_seconds = 25.0
            if "llm_max_retries" not in self.model_fields_set:
                self.llm_max_retries = 1
            if "cors_origins" not in self.model_fields_set:
                vercel_origins = [
                    f"https://{host}"
                    for env_key in ("VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_URL")
                    if (host := os.getenv(env_key))
                ]
                if vercel_origins:
                    self.cors_origins = list(dict.fromkeys(vercel_origins))
        return self

    @property
    def llm_enabled(self) -> bool:
        """Ollama runs locally without a key; hosted providers need one."""
        return self.llm_provider == "ollama" or self.llm_api_key is not None


@lru_cache
def get_settings() -> Settings:
    return Settings()
