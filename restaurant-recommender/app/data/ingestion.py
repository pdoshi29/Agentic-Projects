"""Offline pipeline: raw Zomato CSV -> cleaned ``restaurants.parquet`` + ``metadata.json``."""

from __future__ import annotations

import hashlib
import html
import json
import logging
import math
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from app.config import Settings
from app.data.tags import ALL_TAGS, derive_tags

logger = logging.getLogger(__name__)

HF_REPO_ID = "ManikaSaini/zomato-restaurant-recommendation"
HF_FILENAME = "zomato.csv"
CITY = "Bangalore"

# Raw column name -> internal column name. `reviews_list` and `menu_item` make up most of the
# 570 MB file and are not needed, so they are never read.
RAW_COLUMNS: dict[str, str] = {
    "name": "name",
    "address": "address",
    "location": "location",
    "listed_in(city)": "area",
    "listed_in(type)": "listing_type",
    "cuisines": "cuisines",
    "approx_cost(for two people)": "approx_cost",
    "rate": "rate",
    "votes": "votes",
    "rest_type": "rest_type",
    "online_order": "online_order",
    "book_table": "book_table",
    "dish_liked": "dish_liked",
    "url": "url",
}

OUTPUT_COLUMNS: list[str] = [
    "restaurant_id",
    "name",
    "address",
    "location",
    "city",
    "areas",
    "cuisines",
    "cuisines_display",
    "rating",
    "votes",
    "cost_for_two",
    "budget_tier",
    "rest_type",
    "listing_types",
    "tags",
    "dish_liked",
    "online_order",
    "book_table",
    "url",
    "popularity_score",
]

MAX_DROP_RATIO = 0.3
MAX_TEXT_LENGTH = 200
_MOJIBAKE_MARKERS = ("Ã", "Â")
_MAX_MOJIBAKE_PASSES = 10
_RATING_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?:/\s*5)?\s*$")
_COST_NOISE_RE = re.compile(r"[₹,\s]|rs\.?", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^0-9a-z]+")
_TRUE_VALUES = frozenset({"yes", "y", "true", "1"})


class IngestionError(RuntimeError):
    """Raised when the dataset cannot be turned into valid output artifacts."""


@dataclass(frozen=True)
class IngestionSummary:
    raw_rows: int
    dropped_rows: int
    duplicates_merged: int
    final_rows: int
    locations: int
    cuisines: int
    dataset_version: str


# --------------------------------------------------------------------------- parsing helpers


def fix_text(value: object) -> str | None:
    """Repair repeated UTF-8/Latin-1 mis-decoding (e.g. ``CafÃÂ©`` -> ``Café``) and tidy spacing."""
    if not isinstance(value, str):
        return None
    text = value
    for _ in range(_MAX_MOJIBAKE_PASSES):
        if not any(marker in text for marker in _MOJIBAKE_MARKERS):
            break
        try:
            text = text.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            break
    text = re.sub(r"\s+", " ", html.unescape(text)).strip()
    return text or None


def truncate(text: str | None, max_length: int = MAX_TEXT_LENGTH) -> str | None:
    if text is None or len(text) <= max_length:
        return text
    return text[: max_length - 1].rstrip() + "…"


def _to_float(value: object, noise: re.Pattern[str] | None = None) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        number = float(value)
    elif isinstance(value, str):
        text = noise.sub("", value) if noise else value
        try:
            number = float(text)
        except ValueError:
            return None
    else:
        return None
    return None if math.isnan(number) or math.isinf(number) else number


def parse_rating(value: object) -> float | None:
    """``"4.1/5"``, ``"4.1 /5"``, ``"4.1"`` -> 4.1; ``"NEW"``, ``"-"``, blanks, out of range -> None."""
    if isinstance(value, str):
        match = _RATING_RE.match(value)
        if not match:
            return None
        value = match.group(1)
    rating = _to_float(value)
    if rating is None or not 0 < rating <= 5:
        return None
    return round(rating, 1)


def parse_cost(value: object) -> int | None:
    """``"1,200"``, ``"₹ 800"``, ``450.0`` -> int; missing, zero, negative, or text -> None."""
    cost = _to_float(value, noise=_COST_NOISE_RE)
    if cost is None or cost <= 0:
        return None
    return round(cost)


def parse_votes(value: object) -> int:
    votes = _to_float(value)
    return max(round(votes), 0) if votes is not None else 0


def parse_cuisines(value: object) -> list[str]:
    """Split, trim, and de-duplicate cuisines case-insensitively, keeping the first spelling."""
    text = fix_text(value)
    if text is None:
        return []
    seen: dict[str, str] = {}
    for part in text.split(","):
        cleaned = part.strip()
        if cleaned and cleaned.lower() not in seen:
            seen[cleaned.lower()] = cleaned
    return list(seen.values())


def to_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return isinstance(value, str) and value.strip().lower() in _TRUE_VALUES


def budget_tier(cost: object, low_max: int, medium_max: int) -> str | None:
    cost = _to_float(cost) if cost is not pd.NA else None
    if cost is None:
        return None
    if cost <= low_max:
        return "low"
    if cost <= medium_max:
        return "medium"
    return "high"


def normalize_key(text: object) -> str:
    return _NON_ALNUM_RE.sub(" ", text.lower()).strip() if isinstance(text, str) else ""


def make_restaurant_id(name: object, address: object) -> str:
    key = f"{normalize_key(name)}|{normalize_key(address)}"
    return "r_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _strip_query(url: str | None) -> str | None:
    return url.split("?", 1)[0] if url else None


# --------------------------------------------------------------------------- pipeline steps


def download_raw() -> Path:
    from huggingface_hub import hf_hub_download

    try:
        return Path(hf_hub_download(HF_REPO_ID, HF_FILENAME, repo_type="dataset"))
    except Exception as exc:  # network, auth, or missing-file errors all end the run
        raise IngestionError(f"Could not download {HF_FILENAME} from {HF_REPO_ID}: {exc}") from exc


def load_raw(input_path: Path | None = None) -> pd.DataFrame:
    path = input_path or download_raw()
    try:
        header = pd.read_csv(path, nrows=0).columns
    except (OSError, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        raise IngestionError(f"Could not read {path}: {exc}") from exc

    missing = [column for column in RAW_COLUMNS if column not in header]
    if missing:
        raise IngestionError(f"Dataset is missing required columns: {', '.join(missing)}")

    raw = pd.read_csv(path, usecols=list(RAW_COLUMNS), dtype=object)
    return raw.rename(columns=RAW_COLUMNS)


def clean(raw: pd.DataFrame) -> pd.DataFrame:
    text_columns = ["name", "address", "location", "area", "listing_type", "rest_type"]
    df = pd.DataFrame({column: raw[column].map(fix_text) for column in text_columns})

    df["dish_liked"] = raw["dish_liked"].map(lambda v: truncate(fix_text(v)))
    df["url"] = raw["url"].map(lambda v: _strip_query(fix_text(v)))
    cuisines = raw["cuisines"].map(parse_cuisines)
    df["cuisines"] = cuisines.map(lambda items: [item.lower() for item in items])
    df["cuisines_display"] = cuisines.map(", ".join)
    df["rating"] = raw["rate"].map(parse_rating)
    df["votes"] = raw["votes"].map(parse_votes)
    df["cost_for_two"] = raw["approx_cost"].map(parse_cost)
    df["online_order"] = raw["online_order"].map(to_bool)
    df["book_table"] = raw["book_table"].map(to_bool)
    df["dedupe_key"] = [
        f"{normalize_key(n)}|{normalize_key(a)}" for n, a in zip(df["name"], df["address"])
    ]
    df["restaurant_id"] = [make_restaurant_id(n, a) for n, a in zip(df["name"], df["address"])]
    return df


def validate(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    valid = df["name"].notna() & df["location"].notna() & (df["cuisines"].map(len) > 0)
    dropped = int((~valid).sum())
    total = len(df)

    if total == 0 or dropped == total:
        raise IngestionError("No valid rows remain after validation")
    if dropped / total > MAX_DROP_RATIO:
        raise IngestionError(
            f"Validation dropped {dropped} of {total} rows ({dropped / total:.0%}); "
            "the source format has probably changed"
        )
    if dropped:
        logger.info("Dropped %d rows missing name, location, or cuisines", dropped)
    return df[valid].reset_index(drop=True), dropped


def check_id_collisions(df: pd.DataFrame) -> None:
    keys_per_id = df.groupby("restaurant_id")["dedupe_key"].nunique()
    collisions = keys_per_id[keys_per_id > 1]
    if not collisions.empty:
        raise IngestionError(f"restaurant_id collision for: {', '.join(collisions.index[:5])}")


def _unique_sorted(values: pd.Series) -> list[str]:
    return sorted({str(value) for value in values.dropna()})


def deduplicate(df: pd.DataFrame) -> pd.DataFrame:
    """Merge rows for the same restaurant, keeping the row with the most votes."""
    ordered = df.sort_values("votes", ascending=False, kind="mergesort")
    grouped = ordered.groupby("restaurant_id", sort=False)
    first = ordered.drop_duplicates("restaurant_id", keep="first").set_index("restaurant_id")

    merged = first.drop(columns=["listing_type", "area", "dedupe_key"])
    merged["listing_types"] = grouped["listing_type"].agg(_unique_sorted)
    merged["areas"] = grouped["area"].agg(_unique_sorted)
    return merged.reset_index().sort_values("restaurant_id", kind="mergesort").reset_index(drop=True)


def derive_features(df: pd.DataFrame, settings: Settings) -> pd.DataFrame:
    df = df.copy()
    df["city"] = CITY
    df["budget_tier"] = df["cost_for_two"].map(
        lambda cost: budget_tier(cost, settings.budget_low_max, settings.budget_medium_max)
    )
    df["tags"] = [
        derive_tags(rest_type, listing_types, online_order, book_table)
        for rest_type, listing_types, online_order, book_table in zip(
            df["rest_type"], df["listing_types"], df["online_order"], df["book_table"]
        )
    ]

    max_log_votes = math.log1p(int(df["votes"].max())) if len(df) else 0.0
    df["popularity_score"] = df["votes"].map(
        lambda votes: round(math.log1p(votes) / max_log_votes, 4) if max_log_votes else 0.0
    )
    df["cost_for_two"] = df["cost_for_two"].astype("Int64")
    df["rating"] = df["rating"].astype("float64")
    return df[OUTPUT_COLUMNS]


def build_metadata(df: pd.DataFrame, settings: Settings, source: str) -> dict[str, Any]:
    ratings = df["rating"].dropna()
    return {
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source": source,
        "city": CITY,
        "row_count": len(df),
        "locations": sorted(df["location"].unique().tolist()),
        "areas": sorted({area for areas in df["areas"] for area in areas}),
        "cuisines": sorted({cuisine for cuisines in df["cuisines"] for cuisine in cuisines}),
        "tags": list(ALL_TAGS),
        "budget_tiers": {
            "low": {"min": None, "max": settings.budget_low_max},
            "medium": {"min": settings.budget_low_max + 1, "max": settings.budget_medium_max},
            "high": {"min": settings.budget_medium_max + 1, "max": None},
        },
        "rating_range": {
            "min": float(ratings.min()) if len(ratings) else None,
            "max": float(ratings.max()) if len(ratings) else None,
        },
    }


def write_outputs(
    df: pd.DataFrame, metadata: dict[str, Any], data_path: Path, metadata_path: Path
) -> str:
    """Write both artifacts via temp files so a failed run never leaves partial output."""
    data_path.parent.mkdir(parents=True, exist_ok=True)
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_data = data_path.with_name(data_path.name + ".tmp")
    tmp_metadata = metadata_path.with_name(metadata_path.name + ".tmp")

    try:
        df.to_parquet(tmp_data, index=False)
        dataset_version = hashlib.sha256(tmp_data.read_bytes()).hexdigest()[:12]
        tmp_metadata.write_text(
            json.dumps({"dataset_version": dataset_version, **metadata}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp_data, data_path)
        os.replace(tmp_metadata, metadata_path)
    except OSError as exc:
        raise IngestionError(f"Could not write output files: {exc}") from exc
    finally:
        tmp_data.unlink(missing_ok=True)
        tmp_metadata.unlink(missing_ok=True)
    return dataset_version


def run(
    settings: Settings,
    input_path: Path | None = None,
    data_path: Path | None = None,
    metadata_path: Path | None = None,
) -> IngestionSummary:
    raw = load_raw(input_path)
    if raw.empty:
        raise IngestionError("Dataset is empty")

    cleaned, dropped = validate(clean(raw))
    check_id_collisions(cleaned)
    restaurants = derive_features(deduplicate(cleaned), settings)

    source = str(input_path) if input_path else f"hf://datasets/{HF_REPO_ID}/{HF_FILENAME}"
    metadata = build_metadata(restaurants, settings, source)
    version = write_outputs(
        restaurants,
        metadata,
        data_path or settings.data_path,
        metadata_path or settings.metadata_path,
    )
    return IngestionSummary(
        raw_rows=len(raw),
        dropped_rows=dropped,
        duplicates_merged=len(cleaned) - len(restaurants),
        final_rows=len(restaurants),
        locations=len(metadata["locations"]),
        cuisines=len(metadata["cuisines"]),
        dataset_version=version,
    )
