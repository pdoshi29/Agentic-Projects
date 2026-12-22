from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from frontend.streamlit_app import (
    ApiClient,
    ApiError,
    budget_label,
    build_payload,
    card_html,
    escape_markdown,
    food_photo_id,
    format_cost,
    format_rating,
    photo_pool,
)

APP_PATH = Path(__file__).resolve().parents[2] / "frontend" / "streamlit_app.py"

METADATA: dict[str, Any] = {
    "dataset_version": "abc",
    "city": "Bangalore",
    "row_count": 36,
    "locations": ["BTM", "Indiranagar", "Whitefield"],
    "cuisines": ["chinese", "north indian"],
    "tags": [],
    "budget_tiers": {
        "low": {"min": None, "max": 500},
        "medium": {"min": 501, "max": 1200},
        "high": {"min": 1201, "max": None},
    },
    "rating_range": {"min": 1.8, "max": 4.9},
    "featured": [
        {
            "rank": 1,
            "restaurant_id": "r_feat",
            "name": "Featured Biryani",
            "cuisines": "Biryani, North Indian",
            "rating": 4.6,
            "votes": 2100,
            "estimated_cost_for_two": 800,
            "budget_tier": "medium",
            "location": "Indiranagar",
            "address": "100 Feet Road",
            "rest_type": "Casual Dining",
            "tags": [],
            "dish_liked": "Chicken Biryani",
            "online_order": True,
            "book_table": True,
            "url": "https://example.com/featured",
            "explanation": "Rated 4.6 across 2,100+ votes.",
        }
    ],
}


def _item(rank: int, **overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "rank": rank,
        "restaurant_id": f"r_{rank}",
        "name": f"Place {rank}",
        "cuisines": "North Indian",
        "rating": 4.3,
        "votes": 1250,
        "estimated_cost_for_two": 800,
        "location": "Indiranagar",
        "address": "100 Feet Road",
        "rest_type": "Casual Dining",
        "tags": [],
        "online_order": True,
        "book_table": False,
        "url": None,
        "explanation": f"Reason {rank}.",
    }
    item.update(overrides)
    return item


def _response(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "recommendations": [_item(1), _item(2)],
        "summary": "Two good picks.",
        "relaxed_constraints": [],
        "warnings": [],
        "message": None,
        "resolved_location": "Indiranagar",
        "meta": {
            "source": "llm",
            "model": "openai/gpt-oss-120b",
            "candidates_considered": 20,
            "latency_ms": 1500,
            "cached": False,
        },
    }
    body.update(overrides)
    return body


Handler = Callable[[httpx.Request], httpx.Response]


def _mock_api(recommend: Handler) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/metadata":
            return httpx.Response(200, json=METADATA)
        return recommend(request)

    return handler


# --------------------------------------------------------------------------- API client


def test_client_posts_payload_and_returns_body() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=_response())

    client = ApiClient("http://api.test/", transport=httpx.MockTransport(handler))
    body = client.get_recommendations({"location": "Indiranagar"})

    assert body["meta"]["source"] == "llm"
    assert seen == [{"location": "Indiranagar"}]


def test_client_maps_404_location_with_suggestions() -> None:  # EC-FE-17
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            json={
                "detail": "Location 'Delhi' is not covered.",
                "error_code": "location_not_found",
                "suggestions": ["BTM", "Indiranagar"],
            },
            headers={"X-Request-ID": "req-1"},
        )

    client = ApiClient("http://api.test", transport=httpx.MockTransport(handler))
    with pytest.raises(ApiError) as info:
        client.get_recommendations({"location": "Delhi"})

    assert info.value.kind == "location_not_found"
    assert info.value.field == "location"
    assert info.value.suggestions == ["BTM", "Indiranagar"]
    assert info.value.request_id == "req-1"


def test_client_maps_validation_and_server_errors() -> None:
    responses = iter(
        [
            httpx.Response(
                422,
                json={"detail": [{"loc": ["body", "top_k"], "msg": "must be <= 10"}]},
            ),
            httpx.Response(500, text="<html>Internal error</html>"),
        ]
    )
    client = ApiClient("http://api.test", transport=httpx.MockTransport(lambda _: next(responses)))

    with pytest.raises(ApiError) as validation:
        client.get_recommendations({})
    with pytest.raises(ApiError) as server:
        client.get_recommendations({})

    assert validation.value.kind == "validation"
    assert "top_k: must be <= 10" in validation.value.message
    assert server.value.kind == "server"
    assert "Internal error" not in server.value.message


def test_client_reports_unreachable_api() -> None:  # EC-FE-01
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client = ApiClient("http://api.test", transport=httpx.MockTransport(handler))
    with pytest.raises(ApiError) as info:
        client.get_metadata()

    assert info.value.kind == "connection"
    assert "http://api.test" in info.value.message


# --------------------------------------------------------------------------- formatting


def test_build_payload_omits_any_budget_and_blank_preferences() -> None:
    payload = build_payload(
        location="BTM", budget="any", cuisines=[], min_rating=0, preferences="   ", top_k=5
    )
    assert payload == {"location": "BTM", "cuisines": [], "min_rating": 0.0, "top_k": 5}

    capped = build_payload(
        location="BTM", budget="low", cuisines=["chinese"], min_rating=4, preferences="x" * 400,
        top_k=3,
    )
    assert capped["budget"] == "low"
    assert len(capped["additional_preferences"]) == 300  # EC-FE-14


def test_missing_values_render_friendly_text() -> None:  # EC-FE-08, EC-FE-11, EC-FE-12
    assert format_rating(None) == "Not rated"
    assert format_rating(4.26, 1250) == "4.3/5 (1,250 votes)"
    assert format_cost(None) == "Cost not available"
    assert format_cost(0) == "Cost not available"
    assert format_cost(1200) == "₹1,200 for two"


def test_budget_labels_use_metadata_ranges() -> None:
    tiers = METADATA["budget_tiers"]
    assert budget_label("any", tiers) == "Any budget"
    assert budget_label("low", tiers) == "Low (up to ₹500)"
    assert budget_label("medium", tiers) == "Medium (₹501–₹1,200)"
    assert budget_label("high", tiers) == "High (₹1,201+)"


def test_escape_markdown_neutralizes_links_and_html() -> None:  # EC-FE-10, EC-SEC-04
    escaped = escape_markdown("[click](http://evil) <script>alert(1)</script> **bold**")
    assert "[click](" not in escaped
    assert "<script>" not in escaped
    assert "**bold**" not in escaped


def test_card_html_escapes_api_text_and_unsafe_urls() -> None:  # EC-SEC-04
    markup = card_html(
        _item(
            1,
            name="<script>alert(1)</script>",
            explanation='<img src=x onerror="alert(1)">',
            url="javascript:alert(1)",
        )
    )
    assert "<script>" not in markup
    assert "<img src=x" not in markup
    assert "javascript:" not in markup
    assert "Top pick" in markup
    assert "✓ Online order" in markup
    assert '<img src="https://images.unsplash.com/' in markup

    other = card_html(_item(2, url="https://www.zomato.com/x"))
    assert "zomato" not in other.lower()
    assert "https://www.google.com/maps/search/?api=1&amp;query=Place+2" in other
    assert "Top pick" not in other


def test_food_photos_follow_primary_cuisine_and_avoid_repeats() -> None:
    biryani = {"restaurant_id": "a", "cuisines": "Biryani, North Indian"}
    cafe = {"restaurant_id": "b", "cuisines": "Beverages", "rest_type": "Cafe"}
    steak = {"restaurant_id": "c", "cuisines": "Steak"}

    assert photo_pool(biryani["cuisines"]) == photo_pool("Biryani")
    assert photo_pool(cafe["cuisines"], cafe["rest_type"]) == photo_pool("Cafe")
    assert photo_pool(steak["cuisines"]) != photo_pool("Tea")
    assert food_photo_id(biryani) == food_photo_id(biryani)

    used: list[str] = []
    for idx in range(6):
        used.append(food_photo_id({"restaurant_id": f"b{idx}", "cuisines": "Biryani"}, avoid=used))
    assert len(set(used)) == 6
    assert set(used[:3]) == set(photo_pool("Biryani"))


# --------------------------------------------------------------------------- UI states


@pytest.fixture
def run_app(monkeypatch: pytest.MonkeyPatch) -> Callable[[Handler], AppTest]:
    def factory(handler: Handler) -> AppTest:
        real_client = httpx.Client

        def patched_client(*args: Any, **kwargs: Any) -> httpx.Client:
            kwargs["transport"] = httpx.MockTransport(handler)
            return real_client(*args, **kwargs)

        monkeypatch.setattr(httpx, "Client", patched_client)
        st.cache_data.clear()
        at = AppTest.from_file(str(APP_PATH), default_timeout=30)
        at.run()
        return at

    return factory


def _submit(at: AppTest) -> AppTest:
    at.button(key="search_submit").click().run()
    return at


def _all_text(at: AppTest) -> str:
    parts = [el.value for el in (*at.markdown, *at.caption)]
    parts += [el.value for el in (*at.info, *at.warning, *at.error, *at.success)]
    return "\n".join(str(p) for p in parts)


def test_ui_shows_cards_summary_and_metadata_driven_form(
    run_app: Callable[[Handler], AppTest],
) -> None:
    payloads: list[dict[str, Any]] = []

    def recommend(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(200, json=_response())

    at = run_app(_mock_api(recommend))
    assert not at.exception
    home_text = _all_text(at)
    assert "Featured Biryani" in home_text
    assert "Trending in Bangalore" in home_text
    assert "About PlatePick" in home_text
    assert "zomato" not in home_text.lower()
    assert "dataset" not in home_text.lower()
    assert at.selectbox(key="location").value == "Indiranagar"
    assert at.selectbox(key="location").options == METADATA["locations"]

    at.multiselect(key="cuisines").select("north indian")
    at.slider(key="min_rating").set_value(4.0)
    _submit(at)

    assert not at.exception
    assert payloads == [
        {"location": "Indiranagar", "cuisines": ["north indian"], "min_rating": 4.0, "top_k": 5}
    ]
    text = _all_text(at)
    assert "Two good picks" in text
    assert "Place 1" in text and "Place 2" in text
    assert "4\\.3/5 \\(1,250 votes\\)" in text or "4.3/5 (1,250 votes)" in text
    assert "Reason 1" in text
    assert "Top 2 picks in Indiranagar" in text
    assert "Trending in Bangalore" not in text
    assert "openai" not in text
    assert not at.warning

    next(b for b in at.button if b.label == "← Back to home").click().run()
    assert "Trending in Bangalore" in _all_text(at)
    assert at.multiselect(key="cuisines").value == ["north indian"]


def test_ui_shows_limited_matches_and_fallback_notices(
    run_app: Callable[[Handler], AppTest],
) -> None:  # EC-FE-06, EC-FE-07
    body = _response(
        recommendations=[_item(1)],
        message="Only 1 matching restaurant found in 'Indiranagar'.",
        meta={"source": "fallback", "model": None, "candidates_considered": 1, "latency_ms": 9},
    )
    at = _submit(run_app(_mock_api(lambda _: httpx.Response(200, json=body))))

    assert not at.exception
    assert any("strict" in i.value for i in at.info)
    assert any("temporarily unavailable" in i.value for i in at.info)


def test_ui_shows_empty_state(run_app: Callable[[Handler], AppTest]) -> None:  # EC-FE-05
    body = _response(
        recommendations=[],
        summary=None,
        message="No restaurants in 'BTM' matched your preferences.",
        meta={"source": "empty", "candidates_considered": 0, "latency_ms": 3},
    )
    at = _submit(run_app(_mock_api(lambda _: httpx.Response(200, json=body))))

    assert not at.exception
    assert any("No restaurants" in w.value for w in at.warning)
    assert any("lower minimum rating" in w.value for w in at.warning)


def test_ui_location_error_offers_suggestion_buttons(
    run_app: Callable[[Handler], AppTest],
) -> None:  # EC-FE-17
    def recommend(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            json={
                "detail": "Location is not covered.",
                "error_code": "location_not_found",
                "suggestions": ["BTM", "Whitefield"],
            },
        )

    at = _submit(run_app(_mock_api(recommend)))

    assert not at.exception
    assert any("don't cover that area" in e.value for e in at.error)
    suggestion = next(b for b in at.button if b.label == "Whitefield")
    suggestion.click().run()
    assert at.selectbox(key="location").value == "Whitefield"


def test_ui_handles_unreachable_api_with_retry(
    run_app: Callable[[Handler], AppTest],
) -> None:  # EC-FE-01, EC-FE-02
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    at = run_app(handler)

    assert not at.exception
    assert any("couldn't load PlatePick" in e.value for e in at.error)
    assert any(b.label == "Retry" for b in at.button)
    assert not any(b.key == "search_submit" for b in at.button)


def test_ui_cuisine_shelf_triggers_recommendations(
    run_app: Callable[[Handler], AppTest],
) -> None:
    payloads: list[dict[str, Any]] = []

    def recommend(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(200, json=_response())

    at = run_app(_mock_api(recommend))
    assert not at.exception
    assert "Seven cuisine guides, curated for your table" in _all_text(at)

    at.session_state["pp_cuisine_shelf"] = {
        "id": "north-indian",
        "title": "North Indian",
        "cuisines": ["north indian", "mughlai"],
        "preferences": "tandoor kebabs, rich curries",
        "min_rating": 4.0,
        "nonce": 101,
    }
    at.run()

    assert not at.exception
    assert payloads == [
        {
            "location": "Indiranagar",
            "cuisines": ["north indian"],
            "min_rating": 4.0,
            "additional_preferences": "tandoor kebabs, rich curries",
            "top_k": 5,
        }
    ]
    assert "Two good picks" in _all_text(at)

    next(b for b in at.button if b.label == "← Back to home").click().run()
    assert not at.exception
    assert "Seven cuisine guides, curated for your table" in _all_text(at)
    assert len(payloads) == 1

