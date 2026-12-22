import json
import math
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from app.config import Settings
from app.data import ingestion
from app.data.ingestion import (
    IngestionError,
    budget_tier,
    check_id_collisions,
    clean,
    deduplicate,
    derive_features,
    fix_text,
    load_raw,
    make_restaurant_id,
    parse_cost,
    parse_cuisines,
    parse_rating,
    parse_votes,
    run,
    to_bool,
    truncate,
    validate,
)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
SAMPLE_RAW = FIXTURES / "sample_raw.csv"


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


def raw_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "name": "Test Kitchen",
        "address": "1 Main Road, Indiranagar, Bangalore",
        "location": "Indiranagar",
        "area": "Indiranagar",
        "listing_type": "Delivery",
        "cuisines": "North Indian, Chinese",
        "approx_cost": "800",
        "rate": "4.1/5",
        "votes": "120",
        "rest_type": "Casual Dining",
        "online_order": "Yes",
        "book_table": "No",
        "dish_liked": "Paneer Tikka",
        "url": "https://www.zomato.com/bangalore/test-kitchen?context=abc",
    }
    row.update(overrides)
    return row


def raw_frame(*rows: dict[str, Any]) -> pd.DataFrame:
    return pd.DataFrame(list(rows), dtype=object)


def mojibake(text: str, passes: int) -> str:
    for _ in range(passes):
        text = text.encode("utf-8").decode("latin-1")
    return text


# --------------------------------------------------------------------------- parsing helpers


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("4.1/5", 4.1),
        ("4.1 /5", 4.1),  # EC-DATA-04
        (" 4.1/5 ", 4.1),
        ("4/5", 4.0),
        ("4.1", 4.1),
        (3.85, 3.9),
        ("NEW", None),  # EC-DATA-03
        ("-", None),
        ("", None),
        ("   ", None),
        (None, None),
        (math.nan, None),
        ("6.0/5", None),  # EC-DATA-05
        ("0/5", None),
        ("-1/5", None),
        ("great", None),
        (True, None),
    ],
)
def test_parse_rating(value: object, expected: float | None) -> None:
    assert parse_rating(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("800", 800),
        ("1,200", 1200),  # EC-DATA-06
        (" 1,200 ", 1200),
        ("₹ 450", 450),
        ("Rs. 300", 300),
        ("450.0", 450),
        (650, 650),
        ("0", None),  # EC-DATA-07
        ("-200", None),
        ("abc", None),
        ("", None),
        (None, None),
        (math.nan, None),
    ],
)
def test_parse_cost(value: object, expected: int | None) -> None:
    assert parse_cost(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("120", 120), (55, 55), ("-3", 0), ("many", 0), (None, 0), (math.nan, 0)],
)
def test_parse_votes(value: object, expected: int) -> None:  # EC-DATA-17
    assert parse_votes(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("North Indian, Chinese", ["North Indian", "Chinese"]),
        ("North Indian, ,chinese, Chinese,", ["North Indian", "chinese"]),  # EC-DATA-10
        ("  Cafe  ", ["Cafe"]),
        ("", []),
        (None, []),
        (math.nan, []),
    ],
)
def test_parse_cuisines(value: object, expected: list[str]) -> None:
    assert parse_cuisines(value) == expected


@pytest.mark.parametrize("passes", [1, 2, 4])
def test_fix_text_repairs_repeated_mojibake(passes: int) -> None:  # EC-DATA-12
    assert fix_text(mojibake("Café Down The Alley", passes)) == "Café Down The Alley"


def test_fix_text_repairs_real_dataset_name() -> None:
    raw = pd.read_csv(SAMPLE_RAW, dtype=object)
    garbled = raw.loc[raw["name"].str.contains("Down The Alley", na=False), "name"].iloc[0]

    assert "Ã" in garbled
    assert fix_text(garbled) == "Café Down The Alley"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Café", "Café"),
        ("₹ Corner", "₹ Corner"),
        ("Tom &amp; Jerry", "Tom & Jerry"),
        ("  Too   many\tspaces ", "Too many spaces"),
        ("   ", None),
        (None, None),
        (math.nan, None),
    ],
)
def test_fix_text_leaves_clean_text_alone(value: object, expected: str | None) -> None:
    assert fix_text(value) == expected


def test_truncate() -> None:
    assert truncate("short", 10) == "short"
    assert truncate(None, 10) is None
    long_text = truncate("x" * 50, 10)
    assert long_text is not None and len(long_text) == 10 and long_text.endswith("…")


@pytest.mark.parametrize(
    ("value", "expected"),
    [("Yes", True), ("yes", True), (" Y ", True), ("No", False), ("", False), (None, False)],
)
def test_to_bool(value: object, expected: bool) -> None:  # EC-DATA-19
    assert to_bool(value) is expected


@pytest.mark.parametrize(
    ("cost", "expected"),
    [
        (100, "low"),
        (500, "low"),  # EC-FIL-12
        (501, "medium"),
        (1200, "medium"),
        (1201, "high"),
        (6000, "high"),
        (None, None),
        (math.nan, None),
        (pd.NA, None),
    ],
)
def test_budget_tier_boundaries(cost: object, expected: str | None) -> None:
    assert budget_tier(cost, 500, 1200) == expected


def test_restaurant_id_is_stable_and_normalized() -> None:  # EC-DATA-16, EC-DATA-21
    base = make_restaurant_id("1131 Bar + Kitchen", "100 Feet Road, Indiranagar, Bangalore")

    assert base == make_restaurant_id("1131 Bar + Kitchen", "100 Feet Road, Indiranagar, Bangalore")
    assert base == make_restaurant_id("1131 bar + kitchen ", "100  Feet Road Indiranagar Bangalore")
    assert base.startswith("r_") and len(base) == 14


def test_same_name_different_address_gets_different_ids() -> None:  # EC-DATA-15
    assert make_restaurant_id("Cafe Coffee Day", "MG Road") != make_restaurant_id(
        "Cafe Coffee Day", "Brigade Road"
    )


# --------------------------------------------------------------------------- pipeline steps


def test_clean_produces_expected_columns() -> None:
    cleaned = clean(raw_frame(raw_row()))
    row = cleaned.iloc[0]

    assert row["cuisines"] == ["north indian", "chinese"]
    assert row["cuisines_display"] == "North Indian, Chinese"
    assert row["rating"] == 4.1
    assert row["cost_for_two"] == 800
    assert bool(row["online_order"]) and not bool(row["book_table"])
    assert row["url"] == "https://www.zomato.com/bangalore/test-kitchen"


def test_validate_drops_rows_missing_required_fields() -> None:  # EC-DATA-09, EC-DATA-11
    rows = [raw_row(name=f"R{i}") for i in range(10)]
    rows += [raw_row(name=None), raw_row(name="No Location", location=None)]
    rows += [raw_row(name="No Cuisine", cuisines=" , ")]

    valid, dropped = validate(clean(raw_frame(*rows)))

    assert dropped == 3
    assert len(valid) == 10


def test_validate_fails_when_too_many_rows_are_dropped() -> None:  # EC-DATA-23
    rows = [raw_row(name=f"R{i}") for i in range(5)] + [raw_row(cuisines=None)] * 5

    with pytest.raises(IngestionError, match="source format"):
        validate(clean(raw_frame(*rows)))


def test_validate_fails_when_nothing_is_valid() -> None:  # EC-DATA-24
    with pytest.raises(IngestionError, match="No valid rows"):
        validate(clean(raw_frame(raw_row(cuisines=None))))


def test_deduplicate_keeps_most_voted_row_and_merges_lists() -> None:  # EC-DATA-13, EC-DATA-14
    rows = [
        raw_row(votes="100", rate="4.0/5", area="Indiranagar", listing_type="Delivery"),
        raw_row(votes="250", rate="4.3 /5", area="Old Airport Road", listing_type="Dine-out"),
        raw_row(votes="100", rate="4.0/5", area="Indiranagar", listing_type="Dine-out"),
    ]

    merged = deduplicate(clean(raw_frame(*rows)))

    assert len(merged) == 1
    row = merged.iloc[0]
    assert row["votes"] == 250
    assert row["rating"] == 4.3
    assert row["listing_types"] == ["Delivery", "Dine-out"]
    assert row["areas"] == ["Indiranagar", "Old Airport Road"]


def test_id_collision_is_detected() -> None:  # EC-DATA-20
    cleaned = clean(raw_frame(raw_row(), raw_row(name="Other Place", address="Elsewhere")))
    cleaned["restaurant_id"] = "r_same"

    with pytest.raises(IngestionError, match="collision"):
        check_id_collisions(cleaned)


def test_popularity_is_zero_when_all_votes_are_zero(settings: Settings) -> None:  # EC-DATA-18
    cleaned = clean(raw_frame(raw_row(votes="0"), raw_row(name="B", votes="0")))

    features = derive_features(deduplicate(cleaned), settings)

    assert features["popularity_score"].tolist() == [0.0, 0.0]


def test_derive_features_handles_missing_cost_and_rest_type(settings: Settings) -> None:
    cleaned = clean(raw_frame(raw_row(approx_cost=None, rest_type=None, online_order="No")))

    row = derive_features(deduplicate(cleaned), settings).iloc[0]

    assert pd.isna(row["cost_for_two"])
    assert row["budget_tier"] is None or pd.isna(row["budget_tier"])
    assert list(row["tags"]) == []


def test_load_raw_reports_missing_columns(tmp_path: Path) -> None:  # EC-DATA-02
    path = tmp_path / "bad.csv"
    path.write_text("name,address\nA,B\n", encoding="utf-8")

    with pytest.raises(IngestionError, match="missing required columns: location"):
        load_raw(path)


def test_load_raw_reports_unreadable_file(tmp_path: Path) -> None:
    with pytest.raises(IngestionError, match="Could not read"):
        load_raw(tmp_path / "does-not-exist.csv")


def test_empty_dataset_fails(tmp_path: Path, settings: Settings) -> None:  # EC-DATA-24
    path = tmp_path / "empty.csv"
    path.write_text(",".join(ingestion.RAW_COLUMNS) + "\n", encoding="utf-8")

    with pytest.raises(IngestionError, match="empty"):
        run(settings, path, tmp_path / "out.parquet", tmp_path / "meta.json")


# --------------------------------------------------------------------------- end to end


def run_sample(settings: Settings, out_dir: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    data_path, metadata_path = out_dir / "restaurants.parquet", out_dir / "metadata.json"
    run(settings, SAMPLE_RAW, data_path, metadata_path)
    return pd.read_parquet(data_path), json.loads(metadata_path.read_text(encoding="utf-8"))


def test_pipeline_on_sample_dataset(tmp_path: Path, settings: Settings) -> None:
    df, metadata = run_sample(settings, tmp_path)

    assert list(df.columns) == ingestion.OUTPUT_COLUMNS
    assert df["restaurant_id"].is_unique
    assert len(df) == metadata["row_count"] == 36
    assert "Café Down The Alley" in set(df["name"])
    assert not df["name"].str.contains("Ã|Â").any()
    assert df["rating"].dropna().between(0, 5).all()
    assert df["popularity_score"].between(0, 1).all()
    assert df.loc[df["cost_for_two"].isna(), "budget_tier"].isna().all()

    bar = df[df["name"] == "1131 Bar + Kitchen"].iloc[0]
    assert bar["votes"] == 2861
    assert list(bar["areas"]) == ["Indiranagar", "Old Airport Road"]

    assert metadata["city"] == "Bangalore"
    assert metadata["locations"] == sorted(set(df["location"]))
    assert metadata["budget_tiers"]["medium"] == {"min": 501, "max": 1200}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["metadata.json", "restaurants.parquet"]


def test_pipeline_output_is_deterministic(tmp_path: Path, settings: Settings) -> None:
    first_df, first_meta = run_sample(settings, tmp_path / "a")
    second_df, second_meta = run_sample(settings, tmp_path / "b")

    pd.testing.assert_frame_equal(first_df, second_df)
    assert first_meta["dataset_version"] == second_meta["dataset_version"]


def test_failed_write_leaves_existing_outputs_untouched(  # EC-DATA-22
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_path, metadata_path = tmp_path / "restaurants.parquet", tmp_path / "metadata.json"
    data_path.write_bytes(b"previous")
    metadata_path.write_text("previous", encoding="utf-8")

    def fail(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(pd.DataFrame, "to_parquet", fail)

    with pytest.raises(IngestionError, match="disk full"):
        run(settings, SAMPLE_RAW, data_path, metadata_path)

    assert data_path.read_bytes() == b"previous"
    assert metadata_path.read_text(encoding="utf-8") == "previous"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["metadata.json", "restaurants.parquet"]
