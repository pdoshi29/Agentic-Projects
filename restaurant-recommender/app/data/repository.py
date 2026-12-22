"""In-memory repository over ``restaurants.parquet`` and ``metadata.json``."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pandas as pd

from app.config import Settings, get_settings
from app.data.ingestion import OUTPUT_COLUMNS, build_metadata
from app.data.ingestion import budget_tier as compute_budget_tier
from app.models.request import Budget
from app.models.restaurant import Restaurant


class RepositoryLoadError(RuntimeError):
    """Raised when processed dataset artifacts are missing, unreadable, or invalid."""


def _to_str_list(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list | tuple):
        return [str(item) for item in value]
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        items = tolist()
        if isinstance(items, list):
            return [str(item) for item in items]
    return []


def _to_opt_str(value: object) -> str | None:
    if value is None or not isinstance(value, str):
        return None
    return value or None


def _to_opt_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        num = float(value)
        return None if math.isnan(num) or math.isinf(num) else round(num, 4)
    return None


def _to_opt_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return None if math.isnan(value) or math.isinf(value) else int(value)
    if value is pd.NA:
        return None
    try:
        return int(str(value))
    except ValueError:
        return None


def row_to_restaurant(row: Mapping[str, Any]) -> Restaurant:
    tier_raw = _to_opt_str(row.get("budget_tier"))
    tier = Budget(tier_raw) if tier_raw is not None and tier_raw in Budget._value2member_map_ else None
    rating = _to_opt_float(row.get("rating"))
    popularity = _to_opt_float(row.get("popularity_score")) or 0.0

    return Restaurant(
        restaurant_id=str(row["restaurant_id"]),
        name=str(row["name"]),
        address=str(row["address"]),
        location=str(row["location"]),
        city=str(row["city"]),
        areas=_to_str_list(row.get("areas")),
        cuisines=_to_str_list(row.get("cuisines")),
        cuisines_display=str(row["cuisines_display"]),
        rating=round(rating, 1) if rating is not None else None,
        votes=_to_opt_int(row.get("votes")) or 0,
        cost_for_two=_to_opt_int(row.get("cost_for_two")),
        budget_tier=tier,
        rest_type=_to_opt_str(row.get("rest_type")),
        listing_types=_to_str_list(row.get("listing_types")),
        tags=_to_str_list(row.get("tags")),
        dish_liked=_to_opt_str(row.get("dish_liked")),
        online_order=bool(row.get("online_order", False)),
        book_table=bool(row.get("book_table", False)),
        url=_to_opt_str(row.get("url")),
        popularity_score=popularity,
    )


class RestaurantRepository:
    """Read-only, in-memory store of cleaned restaurant records."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        data_path: Path | None = None,
        metadata_path: Path | None = None,
    ) -> None:
        cfg = settings or get_settings()
        resolved_data = data_path or cfg.data_path
        resolved_meta = metadata_path or cfg.metadata_path

        if not resolved_data.exists():
            raise RepositoryLoadError(
                f"Processed dataset not found at {resolved_data}. "
                "Run `python scripts/ingest.py` first."
            )

        try:
            df = pd.read_parquet(resolved_data)
        except Exception as exc:
            raise RepositoryLoadError(
                f"Failed to load parquet file {resolved_data}: {exc}"
            ) from exc

        missing = [col for col in OUTPUT_COLUMNS if col not in df.columns]
        if missing:
            raise RepositoryLoadError(
                f"Dataset {resolved_data} is missing required columns: {', '.join(missing)}"
            )
        if df.empty:
            raise RepositoryLoadError(f"Dataset {resolved_data} is empty")
        if not df["restaurant_id"].is_unique:
            raise RepositoryLoadError(f"Dataset {resolved_data} has duplicate restaurant_id values")

        # Keep budget_tier aligned with current Settings thresholds (EC-CFG-07).
        df = df[OUTPUT_COLUMNS].copy()
        df["budget_tier"] = df["cost_for_two"].map(
            lambda cost: compute_budget_tier(cost, cfg.budget_low_max, cfg.budget_medium_max)
        )

        self._df: pd.DataFrame = df.reset_index(drop=True)
        self._pos_by_id: dict[str, int] = {
            str(rid): idx for idx, rid in enumerate(self._df["restaurant_id"].tolist())
        }
        self._model_cache: dict[str, Restaurant] = {}
        self._metadata: dict[str, Any] = self._load_or_build_metadata(resolved_meta, cfg)
        self._locations: list[str] = list(self._metadata["locations"])
        self._cuisines: list[str] = list(self._metadata["cuisines"])
        self._city: str = str(self._metadata.get("city", "Bangalore"))
        self._featured: list[Restaurant] = self._compute_featured()

    def _compute_featured(self, limit: int = 5) -> list[Restaurant]:
        ranked_df = self._df.assign(
            _has_rating=self._df["rating"].notna().astype(int),
            _has_cost=self._df["cost_for_two"].notna().astype(int),
            _rating_val=self._df["rating"].fillna(0.0),
            _pop_val=self._df["popularity_score"].fillna(0.0),
        ).sort_values(
            by=["_has_rating", "_has_cost", "_pop_val", "_rating_val", "votes"],
            ascending=[False, False, False, False, False],
            kind="mergesort",
        )

        chosen: list[Restaurant] = []
        seen_ids: set[str] = set()
        seen_names: set[str] = set()
        seen_cuisines: set[str] = set()

        for rid in ranked_df["restaurant_id"].tolist():
            restaurant = self.get_by_id(str(rid))
            if restaurant is None:
                continue
            name_key = restaurant.name.strip().lower()
            primary_cuisine = restaurant.cuisines[0] if restaurant.cuisines else ""
            if name_key in seen_names or (primary_cuisine and primary_cuisine in seen_cuisines):
                continue
            seen_ids.add(restaurant.restaurant_id)
            seen_names.add(name_key)
            if primary_cuisine:
                seen_cuisines.add(primary_cuisine)
            chosen.append(restaurant)
            if len(chosen) >= limit:
                return chosen

        for rid in ranked_df["restaurant_id"].tolist():
            if len(chosen) >= limit:
                break
            rid_str = str(rid)
            if rid_str in seen_ids:
                continue
            restaurant = self.get_by_id(rid_str)
            if restaurant is not None:
                seen_ids.add(rid_str)
                chosen.append(restaurant)
        return chosen

    def _load_or_build_metadata(self, metadata_path: Path, cfg: Settings) -> dict[str, Any]:
        computed = build_metadata(self._df, cfg, source=str(cfg.data_path))
        if not metadata_path.exists():
            return {"dataset_version": "unknown", **computed}

        try:
            stored = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RepositoryLoadError(
                f"Failed to read metadata file {metadata_path}: {exc}"
            ) from exc

        if not isinstance(stored, dict):
            raise RepositoryLoadError(f"Metadata file {metadata_path} must contain a JSON object")

        return {
            **stored,
            "row_count": computed["row_count"],
            "locations": computed["locations"],
            "areas": computed["areas"],
            "cuisines": computed["cuisines"],
            "tags": computed["tags"],
            "budget_tiers": computed["budget_tiers"],
            "rating_range": computed["rating_range"],
        }

    def get_all(self) -> pd.DataFrame:
        """Return a shallow copy so callers cannot add/drop repository columns."""
        return self._df.copy(deep=False)

    def get_locations(self) -> list[str]:
        return list(self._locations)

    def get_cuisines(self) -> list[str]:
        return list(self._cuisines)

    def get_city(self) -> str:
        return self._city

    def get_metadata(self) -> dict[str, Any]:
        return dict(self._metadata)

    def get_featured(self, limit: int = 5) -> list[Restaurant]:
        return list(self._featured[:limit])

    def get_by_id(self, restaurant_id: str) -> Restaurant | None:
        cached = self._model_cache.get(restaurant_id)
        if cached is not None:
            return cached
        pos = self._pos_by_id.get(restaurant_id)
        if pos is None:
            return None
        raw_dict = self._df.iloc[pos].to_dict()
        row_dict: dict[str, Any] = {str(k): v for k, v in raw_dict.items()}
        model = row_to_restaurant(row_dict)
        self._model_cache[restaurant_id] = model
        return model

    def get_by_ids(self, ids: Sequence[str]) -> list[Restaurant]:
        """Return restaurants matching ``ids`` in the exact requested order."""
        results: list[Restaurant] = []
        for restaurant_id in ids:
            restaurant = self.get_by_id(restaurant_id)
            if restaurant is not None:
                results.append(restaurant)
        return results
