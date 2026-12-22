import math
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from pydantic import ValidationError

from app.config import Settings
from app.data.repository import RepositoryLoadError, RestaurantRepository
from app.models.request import Budget, RecommendationRequest

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
SAMPLE_PARQUET = FIXTURES / "sample_restaurants.parquet"
SAMPLE_METADATA = FIXTURES / "sample_metadata.json"


@pytest.fixture
def sample_repo() -> RestaurantRepository:
    settings = Settings(
        _env_file=None,
        data_path=SAMPLE_PARQUET,
        metadata_path=SAMPLE_METADATA,
    )
    return RestaurantRepository(settings)


def make_req(**overrides: Any) -> RecommendationRequest:
    defaults: dict[str, Any] = {"location": "Indiranagar"}
    defaults.update(overrides)
    return RecommendationRequest(**defaults)


# --------------------------------------------------------------------------- request validation


def test_request_normalizes_whitespace_case_and_duplicates() -> None:  # EC-IN-03, 06, 09, 20
    req = make_req(
        location="  Indiranagar  ",
        budget="MEDIUM",
        cuisines=[" North Indian ", "CHINESE", "north indian", ""],
        additional_preferences="   ",
    )

    assert req.location == "Indiranagar"
    assert req.budget == Budget.medium
    assert req.cuisines == ["north indian", "chinese"]
    assert req.additional_preferences is None


def test_request_wraps_single_cuisine_string() -> None:  # EC-IN-11
    req = make_req(cuisines="Chinese")

    assert req.cuisines == ["chinese"]


def test_request_accepts_unicode_and_emojis() -> None:  # EC-IN-24
    req = make_req(location="Café Lane", additional_preferences="cozy spot 🍕 sasta aur accha")

    assert "🍕" in (req.additional_preferences or "")


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"location": ""},  # EC-IN-01, EC-IN-02
        {"location": "    "},
        {"location": 123},
        {"budget": "cheap"},  # EC-IN-06
        {"budget": 500},
        {"cuisines": [f"c{i}" for i in range(11)]},  # EC-IN-12
        {"cuisines": [123]},
        {"min_rating": -0.1},  # EC-IN-13
        {"min_rating": 5.1},
        {"min_rating": math.nan},
        {"min_rating": math.inf},
        {"min_rating": True},
        {"min_rating": "high"},
        {"top_k": 0},  # EC-IN-17
        {"top_k": -2},
        {"top_k": 11},
        {"top_k": True},
        {"top_k": 2.5},
        {"additional_preferences": "x" * 301},  # EC-IN-19
    ],
)
def test_request_rejects_invalid_inputs(bad_fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        make_req(**bad_fields)


# --------------------------------------------------------------------------- repository


def test_repository_loads_sample_dataset(sample_repo: RestaurantRepository) -> None:
    df = sample_repo.get_all()
    meta = sample_repo.get_metadata()

    assert len(df) == 36
    assert meta["row_count"] == 36
    assert meta["city"] == "Bangalore"
    assert "Indiranagar" in sample_repo.get_locations()
    assert "north indian" in sample_repo.get_cuisines()


def test_repository_get_by_ids_preserves_order_and_skips_unknown(
    sample_repo: RestaurantRepository,
) -> None:
    df = sample_repo.get_all()
    first_id = str(df.iloc[0]["restaurant_id"])
    second_id = str(df.iloc[1]["restaurant_id"])

    items = sample_repo.get_by_ids([second_id, "r_missing", first_id])

    assert [r.restaurant_id for r in items] == [second_id, first_id]


def test_repository_converts_null_fields_cleanly(sample_repo: RestaurantRepository) -> None:
    df = sample_repo.get_all()
    null_cost_id = str(df.loc[df["cost_for_two"].isna(), "restaurant_id"].iloc[0])
    null_rate_id = str(df.loc[df["rating"].isna(), "restaurant_id"].iloc[0])

    no_cost = sample_repo.get_by_id(null_cost_id)
    no_rate = sample_repo.get_by_id(null_rate_id)

    assert no_cost is not None
    assert no_cost.cost_for_two is None
    assert no_cost.budget_tier is None
    assert no_rate is not None
    assert no_rate.rating is None


def test_repository_recomputes_budget_tiers_from_settings() -> None:  # EC-CFG-07
    tight_settings = Settings(
        _env_file=None,
        data_path=SAMPLE_PARQUET,
        metadata_path=SAMPLE_METADATA,
        budget_low_max=200,
        budget_medium_max=400,
    )
    repo = RestaurantRepository(tight_settings)
    df = repo.get_all()
    cost_500 = df.loc[df["cost_for_two"] == 500, "budget_tier"]

    assert (cost_500 == "high").all()


def test_repository_protects_against_column_mutation(  # EC-PERF-03
    sample_repo: RestaurantRepository,
) -> None:
    copy_df = sample_repo.get_all()
    copy_df["extra_col"] = 1

    assert "extra_col" not in sample_repo.get_all().columns


def test_repository_missing_file_points_to_ingest_script(tmp_path: Path) -> None:  # EC-CFG-02
    settings = Settings(
        _env_file=None,
        data_path=tmp_path / "missing.parquet",
        metadata_path=tmp_path / "missing.json",
    )
    with pytest.raises(RepositoryLoadError, match="scripts/ingest.py"):
        RestaurantRepository(settings)


def test_repository_corrupt_or_incomplete_parquet_fails(tmp_path: Path) -> None:  # EC-CFG-03
    corrupt = tmp_path / "corrupt.parquet"
    corrupt.write_bytes(b"not a parquet file")
    settings = Settings(_env_file=None, data_path=corrupt, metadata_path=tmp_path / "m.json")
    with pytest.raises(RepositoryLoadError, match="Failed to load parquet"):
        RestaurantRepository(settings)

    bad_schema = tmp_path / "bad_schema.parquet"
    pd.DataFrame({"name": ["Only Name"]}).to_parquet(bad_schema, index=False)
    settings2 = Settings(_env_file=None, data_path=bad_schema, metadata_path=tmp_path / "m.json")
    with pytest.raises(RepositoryLoadError, match="missing required columns"):
        RestaurantRepository(settings2)
