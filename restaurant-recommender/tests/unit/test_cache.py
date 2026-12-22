from __future__ import annotations

import pytest

from app.models.request import Budget, RecommendationRequest
from app.models.response import Meta, RecommendationResponse
from app.services.cache import ResponseCache, build_cache_key


def _dummy_response(label: str) -> RecommendationResponse:
    return RecommendationResponse(
        recommendations=[],
        summary=label,
        meta=Meta(source="llm", model="fake-model", candidates_considered=5, latency_ms=10),
    )


def test_cache_key_normalizes_case_whitespace_aliases_and_cuisine_order() -> None:  # EC-CA-02
    req_a = RecommendationRequest(
        location="BTM Layout",
        budget="MEDIUM",
        cuisines=["North Indian", "Chinese"],
        min_rating=4.0,
        additional_preferences="Family   Friendly",
        top_k=5,
    )
    req_b = RecommendationRequest(
        location="  btm  ",
        budget="medium",
        cuisines=["chinese", "  north indian "],
        min_rating=4.0,
        additional_preferences="  family friendly ",
        top_k=5,
    )

    key_a = build_cache_key(req_a, dataset_version="v1", prompt_version="v1")
    key_b = build_cache_key(req_b, dataset_version="v1", prompt_version="v1")

    assert key_a == key_b


def test_cache_key_differs_on_top_k_budget_rating_and_free_text() -> None:  # EC-CA-03
    base = RecommendationRequest(
        location="Indiranagar",
        budget=Budget.medium,
        cuisines=["north indian"],
        min_rating=4.0,
        additional_preferences="quiet dinner",
        top_k=5,
    )
    diff_top_k = base.model_copy(update={"top_k": 3})
    diff_text = base.model_copy(update={"additional_preferences": "rooftop music"})
    diff_budget = base.model_copy(update={"budget": Budget.high})
    diff_rating = base.model_copy(update={"min_rating": 4.5})

    keys = {
        build_cache_key(r, dataset_version="d1", prompt_version="p1")
        for r in (base, diff_top_k, diff_text, diff_budget, diff_rating)
    }
    assert len(keys) == 5


def test_cache_key_changes_with_dataset_or_prompt_version() -> None:  # EC-CA-04, EC-PR-09
    req = RecommendationRequest(location="Indiranagar")

    k1 = build_cache_key(req, dataset_version="abc123", prompt_version="v1")
    k2 = build_cache_key(req, dataset_version="def456", prompt_version="v1")
    k3 = build_cache_key(req, dataset_version="abc123", prompt_version="v2")

    assert len({k1, k2, k3}) == 3


def test_lru_evicts_least_recently_used_entry() -> None:  # EC-CA-06
    cache = ResponseCache(max_entries=2, ttl_seconds=60.0)
    cache.set("k1", _dummy_response("one"))
    cache.set("k2", _dummy_response("two"))

    # Touch k1 so k2 becomes the least recently used entry.
    assert cache.get("k1") is not None
    cache.set("k3", _dummy_response("three"))

    assert len(cache) == 2
    assert cache.get("k2") is None
    assert cache.get("k1") is not None
    assert cache.get("k3") is not None


def test_ttl_expiration_evicts_stale_entry() -> None:  # EC-CA-05
    now = 100.0
    cache = ResponseCache(max_entries=10, ttl_seconds=30.0, clock=lambda: now)
    cache.set("k1", _dummy_response("fresh"))

    now = 129.9
    assert cache.get("k1") is not None

    now = 130.0
    assert cache.get("k1") is None
    assert len(cache) == 0


def test_zero_ttl_disables_caching() -> None:
    cache = ResponseCache(max_entries=10, ttl_seconds=0)
    cache.set("k1", _dummy_response("never stored"))

    assert cache.get("k1") is None
    assert len(cache) == 0


def test_invalid_cache_limits_rejected() -> None:
    with pytest.raises(ValueError, match="max_entries"):
        ResponseCache(max_entries=0, ttl_seconds=60)
    with pytest.raises(ValueError, match="ttl_seconds"):
        ResponseCache(max_entries=10, ttl_seconds=-1)
