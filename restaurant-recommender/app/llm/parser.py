"""Parse LLM replies and ground them in the candidate set."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator, model_validator

from app.llm.client import LLMError
from app.models.restaurant import Candidate, Restaurant
from app.services.fallback import build_template_explanation

logger = logging.getLogger(__name__)

MAX_EXPLANATION_CHARS = 400
MAX_SUMMARY_CHARS = 500

_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


class LLMRecommendation(BaseModel):
    model_config = ConfigDict(extra="ignore")

    restaurant_id: str
    rank: int | None = None
    explanation: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _accept_id_alias(cls, data: object) -> object:
        # Candidates are shown to the model with an "id" key, so it sometimes echoes that.
        if isinstance(data, dict) and "restaurant_id" not in data and "id" in data:
            return {**data, "restaurant_id": data["id"]}
        return data

    @field_validator("restaurant_id", mode="before")
    @classmethod
    def _id_to_str(cls, value: object) -> object:
        return str(value).strip() if isinstance(value, str | int) else value

    @field_validator("rank", mode="before")
    @classmethod
    def _lenient_rank(cls, value: object) -> int | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
        return None

    @field_validator("explanation", mode="before")
    @classmethod
    def _explanation_to_str(cls, value: object) -> object:
        return value if value is None or isinstance(value, str) else None


class LLMOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    recommendations: list[LLMRecommendation]
    summary: str | None = None

    @field_validator("recommendations", mode="before")
    @classmethod
    def _drop_malformed_items(cls, value: object) -> object:
        if not isinstance(value, list):
            return value
        return [item for item in value if isinstance(item, dict)]

    @field_validator("summary", mode="before")
    @classmethod
    def _summary_to_str(cls, value: object) -> object:
        return value if value is None or isinstance(value, str) else None


@dataclass(frozen=True)
class GroundedRecommendation:
    restaurant: Restaurant
    explanation: str
    from_llm: bool


@dataclass(frozen=True)
class GroundedResult:
    recommendations: list[GroundedRecommendation]
    summary: str | None
    dropped_ids: list[str]


def _clean_text(text: str | None, limit: int) -> str | None:
    if not text:
        return None
    cleaned = " ".join(text.split())
    if not cleaned:
        return None
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1].rstrip() + "…"


def _extract_json_object(raw: str) -> str:
    text = _FENCE_RE.sub("", raw.strip())
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise LLMError(
            "LLM reply contains no JSON object", kind="invalid_response", raw_response=raw
        )
    return text[start : end + 1]


def parse_llm_output(raw: str) -> LLMOutput:
    """Parse a reply into ``LLMOutput``; raise ``LLMError(kind="invalid_response")`` if unusable."""
    try:
        data = json.loads(_extract_json_object(raw))
    except json.JSONDecodeError as exc:
        raise LLMError(
            f"LLM reply is not valid JSON: {exc.msg}", kind="invalid_response", raw_response=raw
        ) from None
    if not isinstance(data, dict):
        raise LLMError("LLM reply is not a JSON object", kind="invalid_response", raw_response=raw)
    try:
        return LLMOutput.model_validate(data)
    except ValidationError as exc:
        raise LLMError(
            f"LLM reply has the wrong shape: {exc.error_count()} validation error(s)",
            kind="invalid_response",
            raw_response=raw,
        ) from None


def ground(output: LLMOutput, candidates: Sequence[Candidate], top_k: int) -> GroundedResult:
    """Keep only real candidates, in rank order, filled to ``top_k`` from the pre-ranked list.

    - IDs not in the candidate set are dropped (EC-PAR-05); an exact, unique restaurant name is
      accepted in place of an ID (EC-PAR-06).
    - Duplicates keep their first occurrence (EC-PAR-08); the list is capped at ``top_k``.
    - If every rank is a distinct integer the list is sorted by rank, otherwise list order is
      used (EC-PAR-11). Displayed ranks are always renumbered 1..n by the formatter.
    - Missing explanations get a template explanation (EC-PAR-12).
    - If the model returns fewer than ``top_k`` valid picks, the remaining slots are filled from
      the pre-ranked candidates with template explanations (EC-PAR-10).
    """
    by_id = {c.restaurant.restaurant_id: c for c in candidates}
    names: dict[str, list[Candidate]] = {}
    for candidate in candidates:
        names.setdefault(candidate.restaurant.name.strip().lower(), []).append(candidate)

    items = list(output.recommendations)
    ranks = [item.rank for item in items]
    if items and all(r is not None for r in ranks) and len(set(ranks)) == len(ranks):
        items.sort(key=lambda item: item.rank or 0)

    chosen: list[GroundedRecommendation] = []
    seen: set[str] = set()
    dropped: list[str] = []

    for item in items:
        match = by_id.get(item.restaurant_id)
        if match is None:
            same_name = names.get(item.restaurant_id.strip().lower(), [])
            match = same_name[0] if len(same_name) == 1 else None
        if match is None:
            dropped.append(item.restaurant_id)
            continue
        candidate = match
        restaurant_id = candidate.restaurant.restaurant_id
        if restaurant_id in seen:
            continue
        seen.add(restaurant_id)
        explanation = _clean_text(item.explanation, MAX_EXPLANATION_CHARS)
        chosen.append(
            GroundedRecommendation(
                restaurant=candidate.restaurant,
                explanation=explanation
                or build_template_explanation(candidate.restaurant, candidate.matched_tags),
                from_llm=explanation is not None,
            )
        )
        if len(chosen) == top_k:
            break

    if dropped:
        logger.warning("Dropped %d LLM recommendation(s) not in the candidate set", len(dropped))
    if not chosen:
        raise LLMError("LLM recommended no restaurants from the candidate set", kind="ungrounded")

    for candidate in candidates:
        if len(chosen) >= top_k:
            break
        if candidate.restaurant.restaurant_id in seen:
            continue
        seen.add(candidate.restaurant.restaurant_id)
        chosen.append(
            GroundedRecommendation(
                restaurant=candidate.restaurant,
                explanation=build_template_explanation(
                    candidate.restaurant, candidate.matched_tags
                ),
                from_llm=False,
            )
        )

    return GroundedResult(
        recommendations=chosen,
        summary=_clean_text(output.summary, MAX_SUMMARY_CHARS),
        dropped_ids=dropped,
    )
