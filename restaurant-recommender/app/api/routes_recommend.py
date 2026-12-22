"""Recommendation endpoint: ``POST /api/v1/recommendations``."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.dependencies import get_recommender, get_request_id
from app.models.request import RecommendationRequest
from app.models.response import ErrorResponse, RecommendationResponse
from app.services.recommender import Recommender

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["recommendations"])


@router.post(
    "/recommendations",
    response_model=RecommendationResponse,
    summary="Generate grounded restaurant recommendations",
    description=(
        "Filters the Bangalore restaurant catalogue strictly against all user constraints, "
        "asks the configured LLM to rank and explain the top candidates, verifies grounding "
        "against the dataset, and falls back to deterministic ranking if the LLM is unavailable."
    ),
    responses={
        404: {
            "model": ErrorResponse,
            "description": "Location is not covered by the dataset; includes closest suggestions.",
        },
        422: {
            "description": "Validation error or unknown cuisine (with similar suggestions).",
        },
        503: {
            "model": ErrorResponse,
            "description": "Service unavailable (dataset not loaded or fallback failed).",
        },
    },
)
async def create_recommendations(
    payload: RecommendationRequest,
    recommender: Annotated[Recommender, Depends(get_recommender)],
    request_id: Annotated[str, Depends(get_request_id)],
) -> RecommendationResponse:
    response = await recommender.recommend(payload)
    logger.info(
        "recommendations completed request_id=%s location=%r resolved_location=%r "
        "budget=%s cuisines=%s min_rating=%s top_k=%d has_preferences=%s "
        "candidates=%d source=%s model=%s cached=%s latency_ms=%d",
        request_id,
        payload.location,
        response.resolved_location,
        payload.budget.value if payload.budget is not None else None,
        payload.cuisines,
        payload.min_rating,
        payload.top_k,
        payload.additional_preferences is not None,
        response.meta.candidates_considered,
        response.meta.source,
        response.meta.model,
        response.meta.cached,
        response.meta.latency_ms,
    )
    return response
