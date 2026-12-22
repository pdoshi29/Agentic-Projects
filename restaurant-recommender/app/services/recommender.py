"""Recommendation pipeline: cache -> candidates -> prompt -> LLM -> parse and ground -> format.

Any ``LLMError`` (or a missing LLM client) produces the deterministic fallback instead.
``LocationNotFoundError`` and ``UnknownCuisineError`` propagate so the API can return 404/422.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from app.config import Settings
from app.data.repository import RestaurantRepository
from app.llm.client import LLMClient, LLMError
from app.llm.parser import GroundedResult, ground, parse_llm_output
from app.llm.prompt_builder import PromptBuilder
from app.models.request import RecommendationRequest
from app.models.response import RecommendationResponse
from app.models.restaurant import Candidate
from app.services import fallback, formatter
from app.services.cache import ResponseCache, build_cache_key
from app.services.filtering import FilteringEngine, SelectionResult

logger = logging.getLogger(__name__)


class RecommendationUnavailableError(RuntimeError):
    """Raised when both the LLM path and the deterministic fallback fail (EC-FB-03)."""


class Recommender:
    def __init__(
        self,
        repo: RestaurantRepository,
        settings: Settings,
        llm_client: LLMClient | None,
        *,
        prompt_builder: PromptBuilder | None = None,
        cache: ResponseCache | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._engine = FilteringEngine(repo, settings)
        self._llm = llm_client
        self._prompts = prompt_builder or PromptBuilder(settings, city=repo.get_city())
        self._cache = cache
        self._dataset_version = str(repo.get_metadata().get("dataset_version", "unknown"))
        self._clock = clock

    @property
    def prompt_version(self) -> str:
        return self._prompts.version

    @property
    def llm_model(self) -> str | None:
        return self._llm.model if self._llm else None

    async def recommend(self, req: RecommendationRequest) -> RecommendationResponse:
        started = self._clock()
        cache_key: str | None = None
        if self._cache is not None:
            cache_key = build_cache_key(
                req,
                dataset_version=self._dataset_version,
                prompt_version=self._prompts.version,
            )
            cached = self._cache.get(cache_key)
            if cached is not None:
                hit_meta = cached.meta.model_copy(
                    update={"cached": True, "latency_ms": self._elapsed_ms(started)}
                )
                return cached.model_copy(update={"meta": hit_meta})

        selection = self._engine.select_candidates_detailed(req)

        if not selection.candidates:
            empty_response = formatter.empty(
                req,
                selection.relaxed_constraints,
                resolved_location=selection.resolved_location,
                warnings=selection.warnings,
                latency_ms=self._elapsed_ms(started),
            )
            if self._cache is not None and cache_key is not None:
                self._cache.set(cache_key, empty_response)
            return empty_response

        if self._llm is not None:
            try:
                result = await self._rank_with_llm(self._llm, req, selection)
            except LLMError as exc:
                logger.warning("LLM ranking failed (%s): %s; using fallback", exc.kind, exc)
            else:
                llm_response = formatter.from_llm(
                    [(item.restaurant, item.explanation) for item in result.recommendations],
                    candidates_considered=len(selection.candidates),
                    relaxed_constraints=selection.relaxed_constraints,
                    summary=result.summary,
                    model=self._llm.model,
                    latency_ms=self._elapsed_ms(started),
                    resolved_location=selection.resolved_location,
                    warnings=selection.warnings,
                    requested_top_k=req.top_k,
                )
                if self._cache is not None and cache_key is not None:
                    self._cache.set(cache_key, llm_response)
                return llm_response

        # Fallback results are intentionally not cached so transient LLM errors recover (EC-FB-05).
        try:
            return fallback.rank_candidates(
                selection.candidates,
                req,
                selection.relaxed_constraints,
                resolved_location=selection.resolved_location,
                warnings=selection.warnings,
                latency_ms=self._elapsed_ms(started),
            )
        except Exception as exc:
            logger.exception("Deterministic fallback failed")
            raise RecommendationUnavailableError(
                "Both LLM ranking and the deterministic fallback failed"
            ) from exc

    async def _rank_with_llm(
        self, llm: LLMClient, req: RecommendationRequest, selection: SelectionResult
    ) -> GroundedResult:
        candidates: list[Candidate] = selection.candidates
        messages = self._prompts.build(
            req,
            candidates,
            resolved_location=selection.resolved_location,
            relaxed_constraints=selection.relaxed_constraints,
        )
        try:
            return ground(parse_llm_output(await llm.complete(messages)), candidates, req.top_k)
        except LLMError as exc:
            if exc.kind not in ("invalid_response", "truncated", "ungrounded"):
                raise
            logger.info("LLM reply unusable (%s); sending one repair request", exc.kind)
            repair = self._prompts.repair_messages(messages, exc.raw_response)
            return ground(parse_llm_output(await llm.complete(repair)), candidates, req.top_k)

    def _elapsed_ms(self, started: float) -> int:
        return max(0, round((self._clock() - started) * 1000))
