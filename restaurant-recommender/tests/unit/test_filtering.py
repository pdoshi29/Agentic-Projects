import math
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from app.config import PROJECT_ROOT, Settings
from app.data.ingestion import OUTPUT_COLUMNS
from app.data.repository import RestaurantRepository
from app.models.request import Budget, RecommendationRequest
from app.models.restaurant import Restaurant
from app.services import fallback, formatter
from app.services.filtering import (
    FilteringEngine,
    LocationNotFoundError,
    UnknownCuisineError,
    resolve_cuisines,
    resolve_location,
)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
SAMPLE_PARQUET = FIXTURES / "sample_restaurants.parquet"
SAMPLE_METADATA = FIXTURES / "sample_metadata.json"
REAL_PARQUET = PROJECT_ROOT / "data" / "processed" / "restaurants.parquet"
REAL_METADATA = PROJECT_ROOT / "data" / "processed" / "metadata.json"


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        data_path=SAMPLE_PARQUET,
        metadata_path=SAMPLE_METADATA,
    )


@pytest.fixture
def repo(settings: Settings) -> RestaurantRepository:
    return RestaurantRepository(settings)


@pytest.fixture
def engine(repo: RestaurantRepository, settings: Settings) -> FilteringEngine:
    return FilteringEngine(repo, settings)


def make_custom_repo(tmp_path: Path, rows: list[dict[str, Any]]) -> RestaurantRepository:
    base: dict[str, Any] = {
        "restaurant_id": "r_1",
        "name": "Alpha",
        "address": "1 Road",
        "location": "TestLoc",
        "city": "Bangalore",
        "areas": ["TestLoc"],
        "cuisines": ["north indian"],
        "cuisines_display": "North Indian",
        "rating": 4.0,
        "votes": 100,
        "cost_for_two": 600,
        "budget_tier": "medium",
        "rest_type": "Casual Dining",
        "listing_types": ["Dine-out"],
        "tags": ["family_friendly"],
        "dish_liked": None,
        "online_order": True,
        "book_table": False,
        "url": "https://example.com/r1",
        "popularity_score": 0.5,
    }
    records = [{**base, **r} for r in rows]
    df = pd.DataFrame(records)[OUTPUT_COLUMNS]
    df["cost_for_two"] = df["cost_for_two"].astype("Int64")
    df["rating"] = df["rating"].astype("float64")
    parquet_path = tmp_path / "custom.parquet"
    df.to_parquet(parquet_path, index=False)
    cfg = Settings(_env_file=None, data_path=parquet_path, metadata_path=tmp_path / "none.json")
    return RestaurantRepository(cfg)


# --------------------------------------------------------------------------- location & cuisine


def test_location_case_whitespace_and_aliases(repo: RestaurantRepository) -> None:  # EC-IN-03, 02
    loc, city_wide, warnings = resolve_location("  indiranagar ", repo)
    assert (loc, city_wide, warnings) == ("Indiranagar", False, [])

    btm, _, _ = resolve_location("BTM Layout", repo)  # EC-COV-02
    assert btm == "BTM"

    jp, _, _ = resolve_location("J.P. Nagar", repo)
    assert jp == "JP Nagar"


def test_location_city_wide_bangalore(  # EC-COV-03
    engine: FilteringEngine, repo: RestaurantRepository
) -> None:
    loc, city_wide, _ = resolve_location("Bengaluru", repo)
    assert loc == "Bangalore" and city_wide is True

    candidates, relaxed = engine.select_candidates(
        RecommendationRequest(location="Bangalore", top_k=10)
    )
    assert len(candidates) == 20  # capped by candidate_pool_size
    assert relaxed == []
    assert len({c.restaurant.location for c in candidates}) > 1


def test_location_typo_auto_resolves_with_warning(  # EC-IN-04
    repo: RestaurantRepository,
) -> None:
    loc, city_wide, warnings = resolve_location("Indranagar", repo)

    assert loc == "Indiranagar"
    assert city_wide is False
    assert len(warnings) == 1 and "Indiranagar" in warnings[0]


def test_location_ambiguous_tie_raises_suggestions(tmp_path: Path) -> None:  # EC-IN-05
    ambiguous_repo = make_custom_repo(
        tmp_path,
        [
            {"restaurant_id": "r_1", "location": "Koramangala 4th Block"},
            {"restaurant_id": "r_2", "location": "Koramangala 5th Block"},
        ],
    )
    with pytest.raises(LocationNotFoundError) as exc_info:
        resolve_location("Koramangala 9th Block", ambiguous_repo)

    assert "Koramangala 4th Block" in exc_info.value.suggestions
    assert "Koramangala 5th Block" in exc_info.value.suggestions


def test_unsupported_city_raises_with_suggestions(repo: RestaurantRepository) -> None:  # EC-COV-01
    with pytest.raises(LocationNotFoundError) as exc_info:
        resolve_location("Delhi", repo)

    assert exc_info.value.city == "Bangalore"
    assert len(exc_info.value.suggestions) > 0


def test_cuisine_aliases_typo_and_unknown_handling(repo: RestaurantRepository) -> None:
    # Alias expansion (EC-FIL-10, EC-FIL-11)
    indian, warnings = resolve_cuisines(["indian"], repo)
    assert "north indian" in indian and "south indian" in indian
    assert warnings == []

    indo_ch, _ = resolve_cuisines(["indo-chinese"], repo)
    assert indo_ch == frozenset({"chinese"})

    cafe_alias, _ = resolve_cuisines(["café"], repo)
    assert "cafe" in cafe_alias

    # Typo recovery
    typo, typo_warn = resolve_cuisines(["italain"], repo)
    assert typo == frozenset({"italian"})
    assert len(typo_warn) == 1

    # Mixed valid + unknown ignores unknown with warning (EC-IN-10)
    mixed, mixed_warn = resolve_cuisines(["north indian", "martian"], repo)
    assert mixed == frozenset({"north indian"})
    assert any("martian" in w for w in mixed_warn)

    # All unknown raises with suggestions (EC-COV-05)
    with pytest.raises(UnknownCuisineError) as exc_info:
        resolve_cuisines(["ethiopian"], repo)
    assert exc_info.value.unknown == ["ethiopian"]


# --------------------------------------------------------------------------- hard filters


def test_individual_and_combined_hard_filters(engine: FilteringEngine) -> None:
    # Location + budget + cuisine + min_rating (all satisfied without relaxation when top_k=1)
    req = RecommendationRequest(
        location="Indiranagar",
        budget=Budget.medium,
        cuisines=["north indian"],
        min_rating=4.0,
        top_k=1,
    )
    candidates, relaxed = engine.select_candidates(req)

    assert relaxed == []
    assert len(candidates) >= 1
    for cand in candidates:
        r = cand.restaurant
        assert r.location == "Indiranagar"
        assert r.budget_tier == Budget.medium
        assert "north indian" in r.cuisines
        assert r.rating is not None and r.rating >= 4.0


def test_null_ratings_excluded_only_when_min_rating_positive(  # EC-FIL-08, EC-IN-14
    engine: FilteringEngine,
) -> None:
    with_zero, _ = engine.select_candidates(
        RecommendationRequest(location="Indiranagar", min_rating=0.0, top_k=5)
    )
    assert any(c.restaurant.rating is None for c in with_zero)

    with_positive, _ = engine.select_candidates(
        RecommendationRequest(location="Indiranagar", min_rating=3.0, top_k=4)
    )
    assert all(
        c.restaurant.rating is not None and c.restaurant.rating >= 3.0 for c in with_positive
    )


def test_null_cost_excluded_when_budget_set_included_when_omitted(  # EC-FIL-09, EC-IN-07
    engine: FilteringEngine,
) -> None:
    # RT Nagar in fixture has 'Anand Vihar' with cost_for_two=None
    without_budget, _ = engine.select_candidates(
        RecommendationRequest(location="RT Nagar", budget=None, top_k=1)
    )
    assert len(without_budget) == 1
    assert without_budget[0].restaurant.cost_for_two is None

    with_budget, relaxed = engine.select_candidates(
        RecommendationRequest(location="RT Nagar", budget=Budget.low, top_k=1)
    )
    assert with_budget == []
    assert relaxed == []  # budget is kept strict and never widened automatically


# --------------------------------------------------------------------------- scoring & ties


def test_preference_tags_boost_score_and_order(tmp_path: Path) -> None:  # EC-PREF-01
    custom_repo = make_custom_repo(
        tmp_path,
        [
            {
                "restaurant_id": "r_no_tag",
                "name": "No Tag Bistro",
                "rating": 4.2,
                "votes": 200,
                "popularity_score": 0.6,
                "tags": [],
            },
            {
                "restaurant_id": "r_tagged",
                "name": "Family Spot",
                "rating": 4.1,
                "votes": 190,
                "popularity_score": 0.59,
                "tags": ["family_friendly", "table_booking"],
            },
        ],
    )
    custom_engine = FilteringEngine(custom_repo, Settings(_env_file=None))

    plain, _ = custom_engine.select_candidates(RecommendationRequest(location="TestLoc", top_k=2))
    assert plain[0].restaurant.restaurant_id == "r_no_tag"

    boosted, _ = custom_engine.select_candidates(
        RecommendationRequest(
            location="TestLoc",
            additional_preferences="family-friendly, book table",
            top_k=2,
        )
    )
    assert boosted[0].restaurant.restaurant_id == "r_tagged"
    assert boosted[0].matched_tags == ["family_friendly", "table_booking"]


def test_deterministic_tie_breaking_when_scores_equal(tmp_path: Path) -> None:  # EC-FIL-13, 15
    custom_repo = make_custom_repo(
        tmp_path,
        [
            {"restaurant_id": "r_b", "name": "Zeta Cafe", "rating": 4.0, "votes": 50},
            {"restaurant_id": "r_a", "name": "Alpha Cafe", "rating": 4.0, "votes": 50},
            {"restaurant_id": "r_c", "name": "More Votes", "rating": 4.0, "votes": 100},
        ],
    )
    custom_engine = FilteringEngine(custom_repo, Settings(_env_file=None))
    candidates, _ = custom_engine.select_candidates(
        RecommendationRequest(location="TestLoc", top_k=3)
    )

    assert [c.restaurant.restaurant_id for c in candidates] == ["r_c", "r_a", "r_b"]


def test_candidate_pool_size_caps_returned_candidates(  # EC-FIL-14
    repo: RestaurantRepository,
) -> None:
    small_pool = Settings(
        _env_file=None,
        data_path=SAMPLE_PARQUET,
        metadata_path=SAMPLE_METADATA,
        candidate_pool_size=3,
    )
    capped_engine = FilteringEngine(repo, small_pool)
    candidates, _ = capped_engine.select_candidates(
        RecommendationRequest(location="Bangalore", top_k=2)
    )

    assert len(candidates) == 3


# --------------------------------------------------------------------------- relaxation


def test_exact_top_k_matches_triggers_no_relaxation(tmp_path: Path) -> None:  # EC-FIL-02
    custom_repo = make_custom_repo(
        tmp_path,
        [
            {"restaurant_id": "r_1", "name": "One"},
            {"restaurant_id": "r_2", "name": "Two"},
        ],
    )
    custom_engine = FilteringEngine(custom_repo, Settings(_env_file=None))
    candidates, relaxed = custom_engine.select_candidates(
        RecommendationRequest(
            location="TestLoc",
            budget=Budget.medium,
            cuisines=["north indian"],
            min_rating=4.0,
            top_k=2,
        )
    )

    assert len(candidates) == 2
    assert relaxed == []


def test_filters_are_never_relaxed_when_fewer_than_top_k_match(
    tmp_path: Path,
) -> None:
    custom_repo = make_custom_repo(
        tmp_path,
        [
            # Strict match (low, 4.0, thai)
            {
                "restaurant_id": "r_strict",
                "name": "Strict Thai",
                "budget_tier": "low",
                "cost_for_two": 400,
                "rating": 4.0,
                "cuisines": ["thai"],
                "cuisines_display": "Thai",
                "votes": 50,
            },
            # Different budget — must NOT be included
            {
                "restaurant_id": "r_budget",
                "name": "Medium Thai",
                "budget_tier": "medium",
                "cost_for_two": 800,
                "rating": 4.8,
                "cuisines": ["thai"],
                "cuisines_display": "Thai",
                "votes": 5000,
                "popularity_score": 1.0,
            },
            # Below min_rating — must NOT be included
            {
                "restaurant_id": "r_rating",
                "name": "Lower Rated Thai",
                "budget_tier": "low",
                "cost_for_two": 350,
                "rating": 3.6,
                "cuisines": ["thai"],
                "cuisines_display": "Thai",
            },
            # Different cuisine — must NOT be included
            {
                "restaurant_id": "r_cuisine",
                "name": "Other Cuisine",
                "budget_tier": "low",
                "cost_for_two": 300,
                "rating": 4.3,
                "cuisines": ["italian"],
                "cuisines_display": "Italian",
            },
        ],
    )
    custom_engine = FilteringEngine(custom_repo, Settings(_env_file=None))
    req = RecommendationRequest(
        location="TestLoc",
        budget=Budget.low,
        cuisines=["thai"],
        min_rating=4.0,
        top_k=4,
    )

    candidates, relaxed = custom_engine.select_candidates(req)

    assert relaxed == []
    assert [c.restaurant.restaurant_id for c in candidates] == ["r_strict"]
    assert candidates[0].strict_match is True


def test_min_rating_is_strictly_enforced_against_unrated(
    tmp_path: Path,
) -> None:
    custom_repo = make_custom_repo(
        tmp_path,
        [{"restaurant_id": "r_unrated", "name": "New Spot", "rating": None, "votes": 0}],
    )
    custom_engine = FilteringEngine(custom_repo, Settings(_env_file=None))

    candidates, relaxed = custom_engine.select_candidates(
        RecommendationRequest(location="TestLoc", min_rating=0.5, top_k=2)
    )

    assert candidates == []
    assert relaxed == []


def test_zero_strict_matches_returns_empty_without_relaxation(  # EC-FIL-01
    engine: FilteringEngine,
) -> None:
    req = RecommendationRequest(
        location="Basavanagudi",
        budget=Budget.high,
        cuisines=["italian"],
        min_rating=4.5,
        top_k=3,
    )
    candidates, relaxed = engine.select_candidates(req)

    assert candidates == []
    assert relaxed == []


# --------------------------------------------------------------------------- fallback & formatter


def test_template_explanation_omits_missing_fields() -> None:  # EC-FB-02
    minimal = Restaurant(
        restaurant_id="r_min",
        name="Minimal",
        address="1 St",
        location="BTM",
        city="Bangalore",
        cuisines=["cafe"],
        cuisines_display="Cafe",
        rating=None,
        votes=0,
        cost_for_two=None,
    )
    text = fallback.build_template_explanation(minimal, matched_tags=["cafe"])

    assert "None" not in text
    assert "nan" not in text.lower()
    assert "₹0" not in text
    assert text == "Serves Cafe, fits your cafe preference."


def test_fallback_ranker_and_formatter_modes(engine: FilteringEngine) -> None:  # EC-FB-01, EC-IN-18
    # Banashankari has only 1 restaurant in the sample fixture -> fewer than top_k=5 (EC-COV-04)
    req = RecommendationRequest(location="Banashankari", top_k=5)
    selection = engine.select_candidates_detailed(req)
    resp = fallback.rank_candidates(
        selection.candidates,
        req,
        selection.relaxed_constraints,
        resolved_location=selection.resolved_location,
        warnings=selection.warnings,
    )

    assert resp.meta.source == "fallback"
    assert len(resp.recommendations) == 1
    assert resp.recommendations[0].rank == 1
    assert resp.message == "Only 1 matching restaurant found in 'Banashankari'."

    # Empty formatter
    empty_resp = formatter.empty(req, ["Dropped cuisine filter"], resolved_location="Banashankari")
    assert empty_resp.recommendations == []
    assert empty_resp.meta.source == "empty"
    assert empty_resp.message is not None

    # LLM formatter + NaN rating guard (EC-API-08)
    nan_rest = selection.candidates[0].restaurant.model_copy(update={"rating": math.nan})
    llm_resp = formatter.from_llm(
        [(nan_rest, "Great coffee and snacks.")],
        candidates_considered=1,
        summary=" Café Down The Alley is the top pick. ",
        model="gpt-4o-mini",
        latency_ms=420,
    )
    assert llm_resp.meta.source == "llm"
    assert llm_resp.recommendations[0].rating is None
    assert llm_resp.summary == "Café Down The Alley is the top pick."


@pytest.mark.skipif(not REAL_PARQUET.exists(), reason="Real processed dataset not built")
def test_milestone_m1_sample_request_on_real_dataset() -> None:
    real_settings = Settings(
        _env_file=None,
        data_path=REAL_PARQUET,
        metadata_path=REAL_METADATA,
    )
    real_repo = RestaurantRepository(real_settings)
    real_engine = FilteringEngine(real_repo, real_settings)

    req = RecommendationRequest(
        location="Indiranagar",
        budget=Budget.medium,
        cuisines=["North Indian"],
        min_rating=4.0,
        additional_preferences="family-friendly",
        top_k=5,
    )
    selection = real_engine.select_candidates_detailed(req)
    response = fallback.rank_candidates(
        selection.candidates,
        req,
        selection.relaxed_constraints,
        resolved_location=selection.resolved_location,
    )

    assert response.meta.source == "fallback"
    assert response.relaxed_constraints == []
    assert len(response.recommendations) == 5
    for idx, item in enumerate(response.recommendations, start=1):
        assert item.rank == idx
        assert item.location == "Indiranagar"
        assert item.budget_tier == Budget.medium
        assert item.rating is not None and item.rating >= 4.0
        assert "north indian" in item.cuisines.lower()
        assert item.explanation.endswith(".")
