"""FastAPI dependency providers backed by ``app.state`` so tests can override any layer."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import Depends, Request

from app.config import Settings, get_settings
from app.data.repository import RestaurantRepository
from app.llm.client import LLMClient
from app.llm.prompt_builder import PromptBuilder
from app.services.cache import ResponseCache
from app.services.recommender import Recommender


class DatasetUnavailableError(RuntimeError):
    """Raised when an endpoint requires the dataset before it has been loaded (EC-API-04)."""


def get_request_id(request: Request) -> str:
    request_id = getattr(request.state, "request_id", None)
    return str(request_id) if request_id else "unknown"


def get_app_settings(request: Request) -> Settings:
    settings = getattr(request.app.state, "settings", None)
    if isinstance(settings, Settings):
        return settings
    return get_settings()


def get_optional_repository(request: Request) -> RestaurantRepository | None:
    repo = getattr(request.app.state, "repository", None)
    return repo if isinstance(repo, RestaurantRepository) else None


def get_repository(
    repo: Annotated[RestaurantRepository | None, Depends(get_optional_repository)],
) -> RestaurantRepository:
    if repo is None:
        raise DatasetUnavailableError("Restaurant dataset is not loaded yet.")
    return repo


def get_llm_client(request: Request) -> LLMClient | None:
    return cast(LLMClient | None, getattr(request.app.state, "llm_client", None))


def get_cache(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ResponseCache:
    cache = getattr(request.app.state, "cache", None)
    if isinstance(cache, ResponseCache):
        return cache
    fallback_cache = ResponseCache(
        max_entries=settings.cache_max_entries,
        ttl_seconds=settings.cache_ttl_seconds,
    )
    request.app.state.cache = fallback_cache
    return fallback_cache


def get_prompt_builder(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
    repo: Annotated[RestaurantRepository, Depends(get_repository)],
) -> PromptBuilder:
    builder = getattr(request.app.state, "prompt_builder", None)
    if isinstance(builder, PromptBuilder):
        return builder
    created = PromptBuilder(settings, city=repo.get_city())
    request.app.state.prompt_builder = created
    return created


def get_recommender(
    repo: Annotated[RestaurantRepository, Depends(get_repository)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    llm_client: Annotated[LLMClient | None, Depends(get_llm_client)],
    cache: Annotated[ResponseCache, Depends(get_cache)],
    prompt_builder: Annotated[PromptBuilder, Depends(get_prompt_builder)],
) -> Recommender:
    return Recommender(
        repo,
        settings,
        llm_client,
        prompt_builder=prompt_builder,
        cache=cache,
    )
