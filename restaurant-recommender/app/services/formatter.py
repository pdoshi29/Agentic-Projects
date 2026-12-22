"""Construct ``RecommendationResponse`` payloads from LLM, fallback, or empty results."""

from __future__ import annotations

import math
from collections.abc import Sequence

from app.models.request import RecommendationRequest
from app.models.response import Meta, RecommendationItem, RecommendationResponse
from app.models.restaurant import Restaurant


def to_recommendation_item(
    rank: int,
    restaurant: Restaurant,
    explanation: str,
) -> RecommendationItem:
    rating = restaurant.rating
    if rating is not None and (math.isnan(rating) or math.isinf(rating)):
        rating = None

    return RecommendationItem(
        rank=rank,
        restaurant_id=restaurant.restaurant_id,
        name=restaurant.name,
        cuisines=restaurant.cuisines_display,
        rating=round(rating, 1) if rating is not None else None,
        votes=restaurant.votes,
        estimated_cost_for_two=restaurant.cost_for_two,
        budget_tier=restaurant.budget_tier,
        location=restaurant.location,
        address=restaurant.address,
        rest_type=restaurant.rest_type,
        tags=list(restaurant.tags),
        dish_liked=restaurant.dish_liked,
        online_order=restaurant.online_order,
        book_table=restaurant.book_table,
        url=restaurant.url,
        explanation=explanation.strip(),
    )


def from_llm(
    ranked: Sequence[tuple[Restaurant, str]],
    *,
    candidates_considered: int,
    relaxed_constraints: Sequence[str] = (),
    summary: str | None = None,
    model: str | None = None,
    latency_ms: int = 0,
    resolved_location: str | None = None,
    warnings: Sequence[str] = (),
    requested_top_k: int | None = None,
) -> RecommendationResponse:
    items = [
        to_recommendation_item(idx, restaurant, explanation)
        for idx, (restaurant, explanation) in enumerate(ranked, start=1)
    ]
    message = _limited_matches_note(len(items), requested_top_k, resolved_location)
    return RecommendationResponse(
        recommendations=items,
        summary=summary.strip() if summary and summary.strip() else None,
        relaxed_constraints=list(relaxed_constraints),
        warnings=list(warnings),
        message=message,
        resolved_location=resolved_location,
        meta=Meta(
            source="llm",
            model=model,
            candidates_considered=candidates_considered,
            latency_ms=max(latency_ms, 0),
        ),
    )


def from_fallback(
    ranked: Sequence[tuple[Restaurant, str]],
    *,
    candidates_considered: int,
    relaxed_constraints: Sequence[str] = (),
    summary: str | None = None,
    model: str | None = None,
    latency_ms: int = 0,
    resolved_location: str | None = None,
    warnings: Sequence[str] = (),
    requested_top_k: int | None = None,
) -> RecommendationResponse:
    items = [
        to_recommendation_item(idx, restaurant, explanation)
        for idx, (restaurant, explanation) in enumerate(ranked, start=1)
    ]
    message = _limited_matches_note(len(items), requested_top_k, resolved_location)
    return RecommendationResponse(
        recommendations=items,
        summary=summary.strip() if summary and summary.strip() else None,
        relaxed_constraints=list(relaxed_constraints),
        warnings=list(warnings),
        message=message,
        resolved_location=resolved_location,
        meta=Meta(
            source="fallback",
            model=model,
            candidates_considered=candidates_considered,
            latency_ms=max(latency_ms, 0),
        ),
    )


def empty(
    req: RecommendationRequest,
    relaxed_constraints: Sequence[str] = (),
    *,
    resolved_location: str | None = None,
    warnings: Sequence[str] = (),
    latency_ms: int = 0,
) -> RecommendationResponse:
    loc = resolved_location or req.location
    return RecommendationResponse(
        recommendations=[],
        summary=None,
        relaxed_constraints=list(relaxed_constraints),
        warnings=list(warnings),
        message=(
            f"No restaurants in '{loc}' matched all of your filters. "
            "Try broadening your budget, lowering the minimum rating, or changing cuisines."
        ),
        resolved_location=resolved_location,
        meta=Meta(
            source="empty",
            model=None,
            candidates_considered=0,
            latency_ms=max(latency_ms, 0),
        ),
    )


def _limited_matches_note(
    returned: int, requested_top_k: int | None, resolved_location: str | None
) -> str | None:
    if requested_top_k is not None and 0 < returned < requested_top_k:
        loc_part = f" in '{resolved_location}'" if resolved_location else ""
        noun = "restaurant" if returned == 1 else "restaurants"
        return f"Only {returned} matching {noun} found{loc_part}."
    return None
