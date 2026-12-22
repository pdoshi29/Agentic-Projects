"""API response models for recommendations, dataset metadata, health, and errors."""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.request import Budget

RecommendationSource = Literal["llm", "fallback", "empty"]
HealthStatus = Literal["ok", "degraded", "unhealthy"]


class RecommendationItem(BaseModel):
    """Single ranked restaurant recommendation enriched from the dataset."""

    model_config = ConfigDict(frozen=True)

    rank: int = Field(..., ge=1)
    restaurant_id: str
    name: str
    cuisines: str
    rating: float | None = None
    votes: int = 0
    estimated_cost_for_two: int | None = None
    budget_tier: Budget | None = None
    location: str
    address: str
    rest_type: str | None = None
    tags: list[str] = Field(default_factory=list)
    dish_liked: str | None = None
    online_order: bool = False
    book_table: bool = False
    url: str | None = None
    explanation: str


class Meta(BaseModel):
    """Execution metadata returned alongside recommendations."""

    model_config = ConfigDict(frozen=True)

    source: RecommendationSource
    model: str | None = None
    candidates_considered: int = Field(0, ge=0)
    latency_ms: int = Field(0, ge=0)
    cached: bool = False


class RecommendationResponse(BaseModel):
    """Top-level response payload for ``POST /api/v1/recommendations``."""

    model_config = ConfigDict(
        frozen=True,
        json_schema_extra={
            "examples": [
                {
                    "recommendations": [
                        {
                            "rank": 1,
                            "restaurant_id": "r_9f2a1b3c4d5e",
                            "name": "Example Kitchen",
                            "cuisines": "North Indian, Chinese",
                            "rating": 4.3,
                            "votes": 1250,
                            "estimated_cost_for_two": 800,
                            "budget_tier": "medium",
                            "location": "Indiranagar",
                            "address": "100 Feet Road, Indiranagar, Bangalore",
                            "rest_type": "Casual Dining",
                            "tags": ["family_friendly", "table_booking"],
                            "dish_liked": "Butter Chicken, Garlic Naan",
                            "online_order": True,
                            "book_table": True,
                            "url": "https://example.com/bangalore/example-kitchen",
                            "explanation": (
                                "Rated 4.3 across 1,250 votes and priced around ₹800 for two, "
                                "its casual, family-friendly dining room fits a weekend dinner."
                            ),
                        }
                    ],
                    "summary": (
                        "Example Kitchen leads for North Indian family dining on a medium budget."
                    ),
                    "relaxed_constraints": [],
                    "warnings": [],
                    "message": None,
                    "resolved_location": "Indiranagar",
                    "meta": {
                        "source": "llm",
                        "model": "openai/gpt-oss-120b",
                        "candidates_considered": 20,
                        "latency_ms": 1420,
                        "cached": False,
                    },
                }
            ]
        },
    )

    recommendations: list[RecommendationItem] = Field(default_factory=list)
    summary: str | None = None
    relaxed_constraints: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    message: str | None = None
    resolved_location: str | None = None
    meta: Meta


class BudgetRange(BaseModel):
    """Inclusive min/max cost-for-two bounds for a budget tier."""

    model_config = ConfigDict(frozen=True)

    min: int | None = None
    max: int | None = None


class RatingRange(BaseModel):
    """Observed minimum and maximum ratings across the dataset."""

    model_config = ConfigDict(frozen=True)

    min: float | None = None
    max: float | None = None

    @field_validator("min", "max", mode="before")
    @classmethod
    def _sanitize_non_finite(cls, value: object) -> object:
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return None
        return value


class MetadataResponse(BaseModel):
    """Dataset metadata exposed by ``GET /api/v1/metadata`` for UI dropdowns."""

    model_config = ConfigDict(
        frozen=True,
        json_schema_extra={
            "examples": [
                {
                    "dataset_version": "c8759d11e99a",
                    "built_at": "2026-12-20T10:06:25+00:00",
                    "city": "Bangalore",
                    "row_count": 12431,
                    "locations": ["BTM", "HSR", "Indiranagar", "JP Nagar", "Whitefield"],
                    "areas": ["BTM", "Brigade Road", "Indiranagar", "Whitefield"],
                    "cuisines": ["biryani", "cafe", "chinese", "north indian", "south indian"],
                    "tags": ["delivery", "family_friendly", "quick_service", "table_booking"],
                    "budget_tiers": {
                        "low": {"min": None, "max": 500},
                        "medium": {"min": 501, "max": 1200},
                        "high": {"min": 1201, "max": None},
                    },
                    "rating_range": {"min": 1.8, "max": 4.9},
                }
            ]
        },
    )

    dataset_version: str
    built_at: str | None = None
    city: str
    row_count: int = Field(..., ge=0)
    locations: list[str]
    areas: list[str] = Field(default_factory=list)
    cuisines: list[str]
    tags: list[str] = Field(default_factory=list)
    budget_tiers: dict[Budget, BudgetRange]
    rating_range: RatingRange
    featured: list[RecommendationItem] = Field(default_factory=list)


class DatasetHealthCheck(BaseModel):
    """Readiness details for the in-memory restaurant dataset."""

    model_config = ConfigDict(frozen=True)

    loaded: bool
    row_count: int = Field(0, ge=0)
    dataset_version: str | None = None


class LLMHealthCheck(BaseModel):
    """Configuration details for the external LLM provider."""

    model_config = ConfigDict(frozen=True)

    configured: bool
    provider: str
    model: str | None = None


class HealthResponse(BaseModel):
    """Liveness and readiness payload returned by ``GET /api/v1/health``."""

    model_config = ConfigDict(
        frozen=True,
        json_schema_extra={
            "examples": [
                {
                    "status": "ok",
                    "dataset_loaded": True,
                    "llm_configured": True,
                    "dataset": {
                        "loaded": True,
                        "row_count": 12431,
                        "dataset_version": "c8759d11e99a",
                    },
                    "llm": {
                        "configured": True,
                        "provider": "groq",
                        "model": "openai/gpt-oss-120b",
                    },
                }
            ]
        },
    )

    status: HealthStatus
    dataset_loaded: bool
    llm_configured: bool
    dataset: DatasetHealthCheck
    llm: LLMHealthCheck


class ErrorResponse(BaseModel):
    """Structured error body for 404, domain 422, 500, and 503 API errors."""

    model_config = ConfigDict(
        frozen=True,
        json_schema_extra={
            "examples": [
                {
                    "detail": (
                        "Location 'Delhi' is not covered (we currently cover Bangalore "
                        "localities). Closest matches: BTM, Indiranagar, Koramangala 5th Block."
                    ),
                    "error_code": "location_not_found",
                    "field": "location",
                    "requested": "Delhi",
                    "city": "Bangalore",
                    "suggestions": ["BTM", "Indiranagar", "Koramangala 5th Block"],
                    "request_id": "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
                }
            ]
        },
    )

    detail: str
    error_code: str
    field: str | None = None
    requested: str | list[str] | None = None
    city: str | None = None
    suggestions: list[str] = Field(default_factory=list)
    request_id: str | None = None
