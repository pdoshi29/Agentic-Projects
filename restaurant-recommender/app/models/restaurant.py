"""Domain models for restaurants and scored candidates."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.request import Budget


class Restaurant(BaseModel):
    """Cleaned restaurant record matching ``restaurants.parquet``."""

    model_config = ConfigDict(frozen=True)

    restaurant_id: str
    name: str
    address: str
    location: str
    city: str
    areas: list[str] = Field(default_factory=list)
    cuisines: list[str] = Field(default_factory=list)
    cuisines_display: str
    rating: float | None = None
    votes: int = 0
    cost_for_two: int | None = None
    budget_tier: Budget | None = None
    rest_type: str | None = None
    listing_types: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    dish_liked: str | None = None
    online_order: bool = False
    book_table: bool = False
    url: str | None = None
    popularity_score: float = 0.0


class Candidate(BaseModel):
    """Pre-ranked candidate passed to the LLM or fallback ranker."""

    model_config = ConfigDict(frozen=True)

    restaurant: Restaurant
    score: float
    matched_tags: list[str] = Field(default_factory=list)
    strict_match: bool = True

    def to_prompt_dict(self) -> dict[str, Any]:
        """Compact representation used when building LLM prompts."""
        r = self.restaurant
        payload: dict[str, Any] = {
            "id": r.restaurant_id,
            "name": r.name,
            "cuisines": r.cuisines_display,
            "rating": r.rating,
            "votes": r.votes,
            "cost_for_two": r.cost_for_two,
            "type": r.rest_type,
            "tags": r.tags,
        }
        if r.dish_liked:
            payload["dishes"] = r.dish_liked
        return payload
