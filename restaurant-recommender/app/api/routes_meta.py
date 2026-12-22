"""Metadata and health endpoints: ``GET /api/v1/metadata`` and ``GET /api/v1/health``."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.api.dependencies import (
    get_app_settings,
    get_llm_client,
    get_optional_repository,
    get_repository,
)
from app.config import Settings
from app.data.repository import RestaurantRepository
from app.llm.client import LLMClient
from app.models.response import (
    DatasetHealthCheck,
    ErrorResponse,
    HealthResponse,
    HealthStatus,
    LLMHealthCheck,
    MetadataResponse,
)
from app.services.fallback import build_template_explanation
from app.services.formatter import to_recommendation_item

router = APIRouter(prefix="/api/v1")


@router.get(
    "/metadata",
    response_model=MetadataResponse,
    tags=["metadata"],
    summary="Fetch dataset metadata for UI dropdowns",
    description=(
        "Returns supported locations, cuisines, tags, budget tier boundaries, "
        "observed rating range, and the active dataset version."
    ),
    responses={
        503: {
            "model": ErrorResponse,
            "description": "Dataset has not been loaded yet.",
        }
    },
)
async def get_metadata(
    repo: Annotated[RestaurantRepository, Depends(get_repository)],
) -> MetadataResponse:
    raw = repo.get_metadata()
    featured = [
        to_recommendation_item(idx, restaurant, build_template_explanation(restaurant))
        for idx, restaurant in enumerate(repo.get_featured(5), start=1)
    ]
    return MetadataResponse(
        dataset_version=str(raw.get("dataset_version", "unknown")),
        built_at=str(raw["built_at"]) if raw.get("built_at") is not None else None,
        city=str(raw.get("city", repo.get_city())),
        row_count=int(raw["row_count"]),
        locations=list(raw["locations"]),
        areas=list(raw.get("areas", [])),
        cuisines=list(raw["cuisines"]),
        tags=list(raw.get("tags", [])),
        budget_tiers=raw["budget_tiers"],
        rating_range=raw["rating_range"],
        featured=featured,
    )


@router.get(
    "/health",
    response_model=HealthResponse,
    tags=["health"],
    summary="Check service liveness and readiness",
    description=(
        "Reports dataset readiness and LLM configuration separately. Returns 200 with "
        "status 'ok' when both are ready, 200 with status 'degraded' when running in "
        "fallback-only mode without an LLM key, and 503 with status 'unhealthy' if the "
        "dataset is not loaded."
    ),
    responses={
        503: {
            "model": HealthResponse,
            "description": "Dataset is missing or not yet loaded.",
        }
    },
)
async def get_health(
    response: Response,
    repo: Annotated[RestaurantRepository | None, Depends(get_optional_repository)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    llm_client: Annotated[LLMClient | None, Depends(get_llm_client)],
) -> HealthResponse:
    dataset_loaded = repo is not None
    llm_configured = llm_client is not None

    if dataset_loaded and repo is not None:
        meta = repo.get_metadata()
        dataset_check = DatasetHealthCheck(
            loaded=True,
            row_count=int(meta["row_count"]),
            dataset_version=str(meta.get("dataset_version", "unknown")),
        )
    else:
        dataset_check = DatasetHealthCheck(loaded=False, row_count=0, dataset_version=None)

    llm_check = LLMHealthCheck(
        configured=llm_configured,
        provider=settings.llm_provider,
        model=llm_client.model if llm_client is not None else settings.llm_model,
    )

    health_status: HealthStatus
    if not dataset_loaded:
        health_status = "unhealthy"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    elif not llm_configured:
        health_status = "degraded"
    else:
        health_status = "ok"

    return HealthResponse(
        status=health_status,
        dataset_loaded=dataset_loaded,
        llm_configured=llm_configured,
        dataset=dataset_check,
        llm=llm_check,
    )
