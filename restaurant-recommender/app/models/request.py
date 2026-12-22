"""Request models and enums for restaurant recommendations."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Budget(StrEnum):
    low = "low"
    medium = "medium"
    high = "high"


class RecommendationRequest(BaseModel):
    """Validated user preferences (Architecture Section 4.3)."""

    model_config = ConfigDict(
        extra="ignore",
        json_schema_extra={
            "examples": [
                {
                    "location": "Indiranagar",
                    "budget": "medium",
                    "cuisines": ["north indian", "chinese"],
                    "min_rating": 4.0,
                    "additional_preferences": "family-friendly, good for a weekend dinner",
                    "top_k": 5,
                }
            ]
        },
    )

    location: str = Field(..., min_length=1, max_length=120)
    budget: Budget | None = None
    cuisines: list[str] = Field(default_factory=list, max_length=10)
    min_rating: float = Field(0.0, ge=0.0, le=5.0, allow_inf_nan=False)
    additional_preferences: str | None = Field(None, max_length=300)
    top_k: int = Field(5, ge=1, le=10)

    @field_validator("location", mode="before")
    @classmethod
    def _clean_location(cls, value: object) -> object:
        if not isinstance(value, str):
            raise ValueError("location must be a string")
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("location must not be blank")
        return cleaned

    @field_validator("budget", mode="before")
    @classmethod
    def _normalize_budget(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, Budget):
            return value
        if isinstance(value, str):
            cleaned = value.strip().lower()
            return cleaned or None
        raise ValueError("budget must be 'low', 'medium', or 'high'")

    @field_validator("cuisines", mode="before")
    @classmethod
    def _normalize_cuisines(cls, value: object) -> object:
        if value is None:
            return []
        if isinstance(value, str):
            items: list[object] = [value]
        elif isinstance(value, list | tuple):
            items = list(value)
        else:
            raise ValueError("cuisines must be a list of strings")

        seen: set[str] = set()
        normalized: list[str] = []
        for item in items:
            if not isinstance(item, str):
                raise ValueError("each cuisine must be a string")
            cleaned = " ".join(item.split()).lower()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                normalized.append(cleaned)
        return normalized

    @field_validator("min_rating", mode="before")
    @classmethod
    def _reject_bool_rating(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("min_rating must be a number")
        return value

    @field_validator("top_k", mode="before")
    @classmethod
    def _reject_bool_top_k(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("top_k must be an integer")
        if isinstance(value, float) and not value.is_integer():
            raise ValueError("top_k must be an integer")
        return value

    @field_validator("additional_preferences", mode="before")
    @classmethod
    def _clean_preferences(cls, value: object) -> object:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("additional_preferences must be a string")
        cleaned = value.strip()
        return cleaned or None
