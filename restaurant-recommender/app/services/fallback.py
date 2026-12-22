"""Deterministic fallback ranker and missing-data-safe template explanations."""

from __future__ import annotations

from collections.abc import Sequence

from app.models.request import RecommendationRequest
from app.models.response import RecommendationResponse
from app.models.restaurant import Candidate, Restaurant
from app.services import formatter
from app.services.preferences import TAG_LABELS


def build_template_explanation(restaurant: Restaurant, matched_tags: Sequence[str] = ()) -> str:
    """Build a factual 1-sentence explanation, omitting any missing fields (EC-FB-02)."""
    parts: list[str] = []

    if restaurant.rating is not None and restaurant.votes > 0:
        parts.append(f"Rated {restaurant.rating:.1f}/5 across {restaurant.votes:,} votes")
    elif restaurant.rating is not None:
        parts.append(f"Rated {restaurant.rating:.1f}/5")
    elif restaurant.votes > 0:
        parts.append(f"Backed by {restaurant.votes:,} votes")

    if restaurant.cuisines_display:
        verb = "serves" if parts else "Serves"
        parts.append(f"{verb} {restaurant.cuisines_display}")

    if restaurant.cost_for_two is not None and restaurant.cost_for_two > 0:
        prefix = "about" if parts else "About"
        parts.append(f"{prefix} ₹{restaurant.cost_for_two:,} for two")

    if matched_tags:
        labels = [TAG_LABELS.get(tag, tag.replace("_", " ")) for tag in matched_tags]
        joined = _join_phrases(labels)
        verb = "fits" if parts else "Fits"
        parts.append(f"{verb} your {joined} preference")

    if not parts:
        return f"Located in {restaurant.location}."

    return ", ".join(parts) + "."


def rank_candidates(
    candidates: Sequence[Candidate],
    req: RecommendationRequest,
    relaxed_constraints: Sequence[str] = (),
    *,
    resolved_location: str | None = None,
    warnings: Sequence[str] = (),
    latency_ms: int = 0,
    model: str | None = None,
) -> RecommendationResponse:
    """Return top ``req.top_k`` pre-ranked candidates with template explanations."""
    if not candidates:
        return formatter.empty(
            req,
            relaxed_constraints,
            resolved_location=resolved_location,
            warnings=warnings,
            latency_ms=latency_ms,
        )

    selected = candidates[: req.top_k]
    ranked = [
        (cand.restaurant, build_template_explanation(cand.restaurant, cand.matched_tags))
        for cand in selected
    ]
    summary = _build_fallback_summary(selected, resolved_location or req.location)
    return formatter.from_fallback(
        ranked,
        candidates_considered=len(candidates),
        relaxed_constraints=relaxed_constraints,
        summary=summary,
        model=model,
        latency_ms=latency_ms,
        resolved_location=resolved_location,
        warnings=warnings,
        requested_top_k=req.top_k,
    )


def _build_fallback_summary(selected: Sequence[Candidate], location: str) -> str:
    top = selected[0].restaurant
    if len(selected) == 1:
        return f"Top match in {location}: {top.name} ({top.cuisines_display})."
    return (
        f"Showing top {len(selected)} matches in {location} ranked by rating and popularity, "
        f"led by {top.name}."
    )


def _join_phrases(items: Sequence[str]) -> str:
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return f"{', '.join(items[:-1])}, and {items[-1]}"
