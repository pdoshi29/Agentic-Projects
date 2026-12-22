"""Calls the real LLM provider. Skipped by default; run with ``pytest -m live``."""

import pytest

from app.config import Settings
from app.data.repository import RestaurantRepository
from app.llm.client import build_llm_client
from app.models.request import Budget, RecommendationRequest
from app.services.recommender import Recommender

pytestmark = pytest.mark.live


async def test_groq_returns_grounded_recommendations() -> None:
    settings = Settings()
    llm = build_llm_client(settings)
    if llm is None:
        pytest.skip("LLM_API_KEY is not set in .env")

    repo = RestaurantRepository(settings)
    req = RecommendationRequest(
        location="Indiranagar",
        budget=Budget.medium,
        cuisines=["North Indian"],
        min_rating=4.0,
        additional_preferences="family-friendly",
        top_k=5,
    )

    response = await Recommender(repo, settings, llm).recommend(req)

    assert response.meta.source == "llm", "LLM call failed and the fallback was used"
    assert len(response.recommendations) == 5
    for item in response.recommendations:
        assert repo.get_by_id(item.restaurant_id) is not None
        assert item.explanation
