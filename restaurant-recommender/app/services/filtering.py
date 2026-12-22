"""Deterministic filtering and candidate scoring (strict user filter matching)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import pandas as pd
from rapidfuzz import fuzz, process

from app.config import Settings, get_settings
from app.data.ingestion import normalize_key
from app.data.repository import RestaurantRepository, row_to_restaurant
from app.models.request import RecommendationRequest
from app.models.restaurant import Candidate
from app.services.preferences import extract_preferences

LOCATION_ALIASES: dict[str, str] = {
    "btm layout": "BTM",
    "hsr layout": "HSR",
    "jp nagar": "JP Nagar",
    "mg road": "MG Road",
    "kr puram": "KR Puram",
    "rt nagar": "RT Nagar",
    "hbr": "HBR Layout",
    "st marks road": "St. Marks Road",
}

CITY_ALIASES: frozenset[str] = frozenset({"bangalore", "bengaluru"})

CUISINE_ALIASES: dict[str, tuple[str, ...]] = {
    "indian": ("indian", "north indian", "south indian", "modern indian"),
    "indo chinese": ("chinese",),
    "indo-chinese": ("chinese",),
    "café": ("cafe", "coffee"),
    "coffee shop": ("cafe", "coffee"),
    "barbecue": ("bbq",),
    "barbeque": ("bbq",),
    "punjabi": ("north indian",),
    "udupi": ("south indian",),
    "sweet": ("mithai", "desserts"),
    "sweets": ("mithai", "desserts"),
    "drinks": ("beverages", "drinks only", "juices"),
}

_FUZZY_LOCATION_THRESHOLD = 86.0
_FUZZY_CUISINE_THRESHOLD = 85.0
_AMBIGUITY_MARGIN = 3.0
_FALLBACK_POPULAR_LOCATIONS = (
    "BTM",
    "Indiranagar",
    "Koramangala 5th Block",
    "JP Nagar",
    "Whitefield",
)


class LocationNotFoundError(ValueError):
    """Raised when the requested location does not match any supported locality."""

    def __init__(self, requested: str, city: str, suggestions: Sequence[str]) -> None:
        self.requested = requested
        self.city = city
        self.suggestions = list(suggestions)
        hint = f" Closest matches: {', '.join(self.suggestions)}." if self.suggestions else ""
        super().__init__(
            f"Location '{requested}' is not covered (we currently cover {city} localities).{hint}"
        )


class UnknownCuisineError(ValueError):
    """Raised when none of the requested cuisines exist in the dataset vocabulary."""

    def __init__(self, unknown: Sequence[str], suggestions: Sequence[str]) -> None:
        self.unknown = list(unknown)
        self.suggestions = list(suggestions)
        joined = ", ".join(f"'{c}'" for c in self.unknown)
        hint = f" Similar cuisines: {', '.join(self.suggestions)}." if self.suggestions else ""
        super().__init__(f"Unknown cuisine(s): {joined}.{hint}")


@dataclass(frozen=True)
class SelectionResult:
    candidates: list[Candidate]
    relaxed_constraints: list[str]
    resolved_location: str
    warnings: list[str]


def _suggest_closest(query: str, choices: Sequence[str], limit: int = 5) -> list[str]:
    if not choices:
        return []
    matches = process.extract(
        query.lower(),
        {choice: choice.lower() for choice in choices},
        scorer=fuzz.WRatio,
        score_cutoff=55.0,
        limit=limit,
    )
    if matches:
        return [str(key) for _, _, key in matches]
    # For completely unrelated inputs (e.g. "Delhi"), offer well-known supported localities.
    defaults = [loc for loc in _FALLBACK_POPULAR_LOCATIONS if loc in choices]
    return defaults or list(choices[:limit])


def resolve_location(raw_location: str, repo: RestaurantRepository) -> tuple[str, bool, list[str]]:
    """Resolve ``raw_location`` to ``(canonical_name, is_city_wide, warnings)``."""
    locations = repo.get_locations()
    city = repo.get_city()
    key = normalize_key(raw_location)

    if key in CITY_ALIASES or key == normalize_key(city):
        return city, True, []

    by_norm: dict[str, str] = {normalize_key(loc): loc for loc in locations}
    if key in by_norm:
        return by_norm[key], False, []

    alias_target = LOCATION_ALIASES.get(key)
    if alias_target and alias_target in locations:
        return alias_target, False, []

    # High-confidence typo recovery, guarded against ambiguous ties (EC-IN-04, EC-IN-05).
    scored = process.extract(
        key,
        {loc: norm for norm, loc in by_norm.items()},
        scorer=fuzz.ratio,
        limit=2,
    )
    if scored:
        _, top_score, top_loc = scored[0]
        runner_up_score = scored[1][1] if len(scored) > 1 else 0.0
        if top_score >= _FUZZY_LOCATION_THRESHOLD and (
            top_score - runner_up_score >= _AMBIGUITY_MARGIN
        ):
            canonical = str(top_loc)
            warnings = [f"Matched location '{raw_location}' to '{canonical}'."]
            return canonical, False, warnings

    raise LocationNotFoundError(
        requested=raw_location,
        city=city,
        suggestions=_suggest_closest(raw_location, locations),
    )


def resolve_cuisines(
    raw_cuisines: Sequence[str], repo: RestaurantRepository
) -> tuple[frozenset[str], list[str]]:
    """Normalize requested cuisines against dataset vocabulary and aliases."""
    if not raw_cuisines:
        return frozenset(), []

    known = set(repo.get_cuisines())
    known_list = repo.get_cuisines()
    resolved: set[str] = set()
    unknown: list[str] = []
    warnings: list[str] = []

    for item in raw_cuisines:
        cleaned = " ".join(item.split()).lower()
        if not cleaned:
            continue
        if cleaned in known:
            resolved.add(cleaned)
            continue

        alias_hits = [c for c in CUISINE_ALIASES.get(cleaned, ()) if c in known]
        if alias_hits:
            resolved.update(alias_hits)
            continue

        scored = process.extract(cleaned, known_list, scorer=fuzz.ratio, limit=2)
        if scored:
            top_cuisine, top_score, _ = scored[0]
            runner_up = scored[1][1] if len(scored) > 1 else 0.0
            if top_score >= _FUZZY_CUISINE_THRESHOLD and (
                top_score - runner_up >= _AMBIGUITY_MARGIN
            ):
                resolved.add(str(top_cuisine))
                warnings.append(f"Matched cuisine '{cleaned}' to '{top_cuisine}'.")
                continue

        unknown.append(cleaned)

    if not resolved and unknown:
        suggestions = _suggest_closest(unknown[0], known_list)
        raise UnknownCuisineError(unknown=unknown, suggestions=suggestions)

    if unknown:
        joined = ", ".join(f"'{c}'" for c in unknown)
        warnings.append(f"Ignored unknown cuisine(s): {joined}.")

    return frozenset(resolved), warnings


def _row_has_cuisine(value: object, target_cuisines: frozenset[str]) -> bool:
    if isinstance(value, list | tuple):
        return any(str(c) in target_cuisines for c in value)
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        items = tolist()
        if isinstance(items, list):
            return any(str(c) in target_cuisines for c in items)
    return False


def _apply_hard_filters(
    loc_df: pd.DataFrame,
    *,
    allowed_budgets: frozenset[str] | None,
    min_rating: float,
    target_cuisines: frozenset[str],
) -> pd.Series:
    mask = pd.Series(True, index=loc_df.index)

    if min_rating > 0.0:
        mask &= loc_df["rating"].notna() & (loc_df["rating"] >= min_rating)

    if allowed_budgets is not None:
        mask &= loc_df["budget_tier"].notna() & loc_df["budget_tier"].isin(allowed_budgets)

    if target_cuisines:
        mask &= loc_df["cuisines"].map(lambda vals: _row_has_cuisine(vals, target_cuisines))

    return mask


class FilteringEngine:
    """Selects and scores top candidate restaurants for a request."""

    def __init__(self, repo: RestaurantRepository, settings: Settings | None = None) -> None:
        self._repo = repo
        self._settings = settings or get_settings()

    def select_candidates_detailed(self, req: RecommendationRequest) -> SelectionResult:
        resolved_location, is_city_wide, warnings = resolve_location(req.location, self._repo)
        target_cuisines, cuisine_warnings = resolve_cuisines(req.cuisines, self._repo)
        warnings.extend(cuisine_warnings)

        df = self._repo.get_all()
        loc_mask = (
            df["city"] == resolved_location if is_city_wide else df["location"] == resolved_location
        )
        loc_df = df.loc[loc_mask]
        if loc_df.empty:
            return SelectionResult(
                candidates=[],
                relaxed_constraints=[],
                resolved_location=resolved_location,
                warnings=warnings,
            )

        allowed_budgets: frozenset[str] | None = (
            frozenset({req.budget.value}) if req.budget is not None else None
        )
        strict_mask = _apply_hard_filters(
            loc_df,
            allowed_budgets=allowed_budgets,
            min_rating=req.min_rating,
            target_cuisines=target_cuisines,
        )

        matched_df = loc_df.loc[strict_mask]
        if matched_df.empty:
            return SelectionResult(
                candidates=[],
                relaxed_constraints=[],
                resolved_location=resolved_location,
                warnings=warnings,
            )

        pref_signals = extract_preferences(req.additional_preferences)
        preferred_tags = set(pref_signals.preferred_tags)
        candidates = self._score_and_rank(
            matched_df=matched_df,
            strict_mask=strict_mask,
            preferred_tags=preferred_tags,
        )
        return SelectionResult(
            candidates=candidates[: self._settings.candidate_pool_size],
            relaxed_constraints=[],
            resolved_location=resolved_location,
            warnings=warnings,
        )

    def select_candidates(self, req: RecommendationRequest) -> tuple[list[Candidate], list[str]]:
        """Return ``(top_n_candidates, relaxed_constraints)`` per Architecture Section 4.4."""
        result = self.select_candidates_detailed(req)
        return result.candidates, result.relaxed_constraints

    def _score_and_rank(
        self,
        *,
        matched_df: pd.DataFrame,
        strict_mask: pd.Series,
        preferred_tags: set[str],
    ) -> list[Candidate]:
        cfg = self._settings
        total_w = (
            cfg.score_weight_rating + cfg.score_weight_popularity + cfg.score_weight_preferences
        )
        w_rating = cfg.score_weight_rating / total_w
        w_pop = cfg.score_weight_popularity / total_w
        w_pref = cfg.score_weight_preferences / total_w

        scored: list[Candidate] = []
        strict_flags = [bool(flag) for flag in strict_mask.loc[matched_df.index].tolist()]
        for (_, row), is_strict in zip(matched_df.iterrows(), strict_flags, strict=True):
            raw_dict = row.to_dict()
            row_dict: dict[str, Any] = {str(k): v for k, v in raw_dict.items()}
            restaurant = self._repo.get_by_id(str(row_dict["restaurant_id"])) or row_to_restaurant(
                row_dict
            )

            norm_rating = (restaurant.rating / 5.0) if restaurant.rating is not None else 0.0
            matched_tags = [tag for tag in restaurant.tags if tag in preferred_tags]
            tag_ratio = (len(matched_tags) / len(preferred_tags)) if preferred_tags else 0.0

            raw_score = (
                w_rating * norm_rating + w_pop * restaurant.popularity_score + w_pref * tag_ratio
            )
            scored.append(
                Candidate(
                    restaurant=restaurant,
                    score=round(raw_score, 4),
                    matched_tags=matched_tags,
                    strict_match=is_strict,
                )
            )

        # Strict matches first, then score, votes, rating, name, and ID for deterministic ties.
        scored.sort(
            key=lambda c: (
                -int(c.strict_match),
                -c.score,
                -c.restaurant.votes,
                -(c.restaurant.rating if c.restaurant.rating is not None else -1.0),
                c.restaurant.name.lower(),
                c.restaurant.restaurant_id,
            )
        )
        return scored
