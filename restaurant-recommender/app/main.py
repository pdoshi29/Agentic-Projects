"""FastAPI application factory, lifespan startup, middleware, and error handlers."""

from __future__ import annotations

import logging
import os
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, MutableMapping
from contextlib import asynccontextmanager
from enum import Enum
from typing import Any

from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.routing import Match, Mount

from app.api import routes_meta, routes_recommend
from app.api.dependencies import DatasetUnavailableError, get_request_id
from app.config import PROJECT_ROOT, Settings, get_settings
from app.data.repository import RestaurantRepository
from app.llm.client import LLMClient, build_llm_client
from app.llm.prompt_builder import PromptBuilder
from app.models.response import ErrorResponse
from app.services.cache import ResponseCache
from app.services.filtering import LocationNotFoundError, UnknownCuisineError
from app.services.recommender import RecommendationUnavailableError

logger = logging.getLogger(__name__)

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class _Unset(Enum):
    token = "UNSET"


_UNSET = _Unset.token


def _resolve_request_id(raw_header: str | None) -> str:
    if raw_header:
        candidate = raw_header.strip()
        if _VALID_REQUEST_ID_RE.match(candidate):
            return candidate
    return str(uuid.uuid4())


def _configure_logging(level: str) -> None:
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(
            level=level,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )
    logging.getLogger("app").setLevel(level)


def _error_json_response(
    status_code: int,
    payload: ErrorResponse,
    request_id: str,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(),
        headers={REQUEST_ID_HEADER: request_id},
    )


def create_app(
    settings: Settings | None = None,
    *,
    repository: RestaurantRepository | None | _Unset = _UNSET,
    llm_client: LLMClient | None | _Unset = _UNSET,
    cache: ResponseCache | None = None,
) -> FastAPI:
    """Construct the FastAPI application and wire startup dependencies."""
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        _configure_logging(cfg.log_level)
        app.state.settings = cfg

        if repository is _UNSET:
            loaded_repo: RestaurantRepository | None = RestaurantRepository(cfg)
        else:
            loaded_repo = repository
        app.state.repository = loaded_repo

        if loaded_repo is not None:
            app.state.prompt_builder = PromptBuilder(cfg, city=loaded_repo.get_city())
        else:
            app.state.prompt_builder = None

        owns_llm = False
        if llm_client is _UNSET:
            active_llm = build_llm_client(cfg)
            owns_llm = active_llm is not None
        else:
            active_llm = llm_client
        app.state.llm_client = active_llm

        if not isinstance(getattr(app.state, "cache", None), ResponseCache):
            app.state.cache = cache or ResponseCache(
                max_entries=cfg.cache_max_entries,
                ttl_seconds=cfg.cache_ttl_seconds,
            )

        logger.info(
            "Application startup complete "
            "(dataset_loaded=%s, llm_configured=%s, provider=%s, model=%s)",
            loaded_repo is not None,
            active_llm is not None,
            cfg.llm_provider,
            active_llm.model if active_llm is not None else cfg.llm_model,
        )
        try:
            yield
        finally:
            if owns_llm and active_llm is not None:
                aclose = getattr(active_llm, "aclose", None)
                if callable(aclose):
                    await aclose()

    openapi_tags = [
        {
            "name": "recommendations",
            "description": "Ranked, dataset-grounded restaurant recommendations.",
        },
        {
            "name": "metadata",
            "description": "Supported localities, cuisines, tags, and budget/rating ranges.",
        },
        {
            "name": "health",
            "description": "Service liveness and readiness checks.",
        },
    ]

    app = FastAPI(
        title="PlatePick Recommendation API",
        version="0.1.0",
        description=(
            "Recommends Bangalore restaurants from the PlatePick restaurant catalogue using "
            "deterministic hard filtering followed by grounded LLM ranking and explanations."
        ),
        openapi_tags=openapi_tags,
        lifespan=lifespan,
    )

    # Pre-populate state when fakes/overrides are passed so non-lifespan ASGI calls work too.
    app.state.settings = cfg
    app.state.repository = None if repository is _UNSET else repository
    app.state.llm_client = None if llm_client is _UNSET else llm_client
    app.state.prompt_builder = (
        PromptBuilder(cfg, city=repository.get_city())
        if isinstance(repository, RestaurantRepository)
        else None
    )
    app.state.cache = cache or ResponseCache(
        max_entries=cfg.cache_max_entries,
        ttl_seconds=cfg.cache_ttl_seconds,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Accept", REQUEST_ID_HEADER],
        expose_headers=[REQUEST_ID_HEADER],
    )

    @app.middleware("http")
    async def attach_request_id(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = _resolve_request_id(request.headers.get(REQUEST_ID_HEADER))
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = request_id
        return response

    @app.exception_handler(LocationNotFoundError)
    async def handle_location_not_found(
        request: Request,
        exc: LocationNotFoundError,
    ) -> JSONResponse:
        request_id = get_request_id(request)
        logger.info(
            "location not found request_id=%s requested=%r suggestions=%s",
            request_id,
            exc.requested,
            exc.suggestions,
        )
        body = ErrorResponse(
            detail=str(exc),
            error_code="location_not_found",
            field="location",
            requested=exc.requested,
            city=exc.city,
            suggestions=exc.suggestions,
            request_id=request_id,
        )
        return _error_json_response(status.HTTP_404_NOT_FOUND, body, request_id)

    @app.exception_handler(UnknownCuisineError)
    async def handle_unknown_cuisine(
        request: Request,
        exc: UnknownCuisineError,
    ) -> JSONResponse:
        request_id = get_request_id(request)
        logger.info(
            "unknown cuisine request_id=%s unknown=%s suggestions=%s",
            request_id,
            exc.unknown,
            exc.suggestions,
        )
        body = ErrorResponse(
            detail=str(exc),
            error_code="unknown_cuisine",
            field="cuisines",
            requested=exc.unknown,
            suggestions=exc.suggestions,
            request_id=request_id,
        )
        return _error_json_response(status.HTTP_422_UNPROCESSABLE_CONTENT, body, request_id)

    @app.exception_handler(RecommendationUnavailableError)
    async def handle_recommendation_unavailable(
        request: Request,
        exc: RecommendationUnavailableError,
    ) -> JSONResponse:
        request_id = get_request_id(request)
        logger.error("recommendation pipeline unavailable request_id=%s: %s", request_id, exc)
        body = ErrorResponse(
            detail="Recommendation service is temporarily unavailable. Please try again shortly.",
            error_code="service_unavailable",
            request_id=request_id,
        )
        return _error_json_response(status.HTTP_503_SERVICE_UNAVAILABLE, body, request_id)

    @app.exception_handler(DatasetUnavailableError)
    async def handle_dataset_unavailable(
        request: Request,
        exc: DatasetUnavailableError,
    ) -> JSONResponse:
        request_id = get_request_id(request)
        logger.error("dataset unavailable request_id=%s: %s", request_id, exc)
        body = ErrorResponse(
            detail="Restaurant dataset is not loaded yet. Please try again shortly.",
            error_code="dataset_unavailable",
            request_id=request_id,
        )
        return _error_json_response(status.HTTP_503_SERVICE_UNAVAILABLE, body, request_id)

    @app.exception_handler(Exception)
    async def handle_unhandled_exception(
        request: Request,
        exc: Exception,
    ) -> JSONResponse:
        request_id = get_request_id(request)
        logger.exception("unhandled error request_id=%s", request_id, exc_info=exc)
        body = ErrorResponse(
            detail="An unexpected internal error occurred.",
            error_code="internal_error",
            request_id=request_id,
        )
        return _error_json_response(status.HTTP_500_INTERNAL_SERVER_ERROR, body, request_id)

    app.include_router(routes_recommend.router)
    app.include_router(routes_meta.router)
    # On Vercel, public/ is normally served by the CDN before the function is reached; mounting it
    # here is a harmless fallback and serves the site when running locally.
    site_dir = PROJECT_ROOT / "public"
    if site_dir.is_dir():
        app.router.routes.append(
            _StaticSiteMount("/", app=StaticFiles(directory=site_dir, html=True), name="site")
        )
    return app


class _StaticSiteMount(Mount):
    """Serves static files at ``/`` without intercepting ``/api/*`` method/404 handling."""

    def matches(self, scope: MutableMapping[str, Any]) -> tuple[Match, MutableMapping[str, Any]]:
        path = str(scope.get("path", ""))
        if path == "/api" or path.startswith("/api/"):
            return Match.NONE, {}
        return super().matches(scope)


def build_default_app() -> FastAPI:
    """Build the module-level ASGI app.

    On Vercel the dataset and LLM client are loaded eagerly at import time, so requests work
    even if the serverless adapter does not run the ASGI lifespan, and warm invocations reuse them.
    Errors during cold-start loading are logged rather than crashing module import so
    ``/api/v1/health`` can still report structured JSON diagnostics.
    """
    cfg = get_settings()
    if os.getenv("VERCEL"):
        loaded_repo: RestaurantRepository | None = None
        loaded_llm: LLMClient | None = None
        try:
            loaded_repo = RestaurantRepository(cfg)
        except Exception as exc:
            logger.exception("Failed to load dataset on cold start: %s", exc)
        try:
            loaded_llm = build_llm_client(cfg)
        except Exception as exc:
            logger.exception("Failed to initialize LLM client on cold start: %s", exc)
        return create_app(cfg, repository=loaded_repo, llm_client=loaded_llm)
    return create_app(cfg)


app = build_default_app()
