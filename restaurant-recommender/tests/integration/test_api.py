from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_recommender
from app.config import Settings
from app.data.repository import RepositoryLoadError, RestaurantRepository
from app.llm.client import FakeLLMClient, LLMError
from app.main import REQUEST_ID_HEADER, create_app
from app.models.request import RecommendationRequest
from app.services.recommender import Recommender

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
SAMPLE_PARQUET = FIXTURES / "sample_restaurants.parquet"
SAMPLE_METADATA = FIXTURES / "sample_metadata.json"


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        data_path=SAMPLE_PARQUET,
        metadata_path=SAMPLE_METADATA,
        cors_origins=["http://localhost:8501"],
    )


@pytest.fixture
def repo(settings: Settings) -> RestaurantRepository:
    return RestaurantRepository(settings)


def _candidate_ids(
    repo: RestaurantRepository, settings: Settings, **overrides: Any
) -> list[str]:
    fields: dict[str, Any] = {"location": "Indiranagar", "top_k": 3}
    fields.update(overrides)
    recommender = Recommender(repo, settings, llm_client=None)
    selection = recommender._engine.select_candidates_detailed(RecommendationRequest(**fields))
    return [c.restaurant.restaurant_id for c in selection.candidates]


def _llm_json(*rids: str, summary: str = "Top Indiranagar picks.") -> str:
    return json.dumps(
        {
            "recommendations": [
                {"restaurant_id": rid, "rank": idx, "explanation": f"Grounded reason {idx}."}
                for idx, rid in enumerate(rids, start=1)
            ],
            "summary": summary,
        }
    )


def test_valid_request_returns_200_and_documented_contract(
    repo: RestaurantRepository, settings: Settings
) -> None:  # EC-API-10
    ids = _candidate_ids(repo, settings, top_k=2)
    fake = FakeLLMClient([_llm_json(*ids[:2])], model="openai/gpt-oss-120b")
    app = create_app(settings=settings, repository=repo, llm_client=fake)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/recommendations",
            json={
                "location": "Indiranagar",
                "additional_preferences": "family-friendly",
                "top_k": 2,
            },
        )

    assert resp.status_code == 200
    assert resp.headers.get(REQUEST_ID_HEADER)
    body = resp.json()
    assert body["resolved_location"] == "Indiranagar"
    assert body["summary"] == "Top Indiranagar picks."
    assert body["relaxed_constraints"] == []
    assert body["meta"]["source"] == "llm"
    assert body["meta"]["model"] == "openai/gpt-oss-120b"
    assert body["meta"]["candidates_considered"] == len(ids)
    assert body["meta"]["cached"] is False
    assert isinstance(body["meta"]["latency_ms"], int)

    recs = body["recommendations"]
    assert len(recs) == 2
    assert [r["restaurant_id"] for r in recs] == list(ids[:2])
    assert [r["rank"] for r in recs] == [1, 2]
    for item in recs:
        assert repo.get_by_id(item["restaurant_id"]) is not None
        assert item["name"]
        assert item["cuisines"]
        assert item["explanation"]


def test_request_id_preserved_and_logged(
    repo: RestaurantRepository, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    ids = _candidate_ids(repo, settings)
    fake = FakeLLMClient([_llm_json(ids[0])])
    app = create_app(settings=settings, repository=repo, llm_client=fake)

    with caplog.at_level(logging.INFO, logger="app"), TestClient(app) as client:
        resp = client.post(
            "/api/v1/recommendations",
            headers={REQUEST_ID_HEADER: "req-test-42"},
            json={
                "location": "Indiranagar",
                "additional_preferences": "secret-preference-phrase",
                "top_k": 1,
            },
        )

    assert resp.status_code == 200
    assert resp.headers[REQUEST_ID_HEADER] == "req-test-42"
    logged = "\n".join(caplog.messages)
    assert "req-test-42" in logged
    assert "source=llm" in logged
    assert "candidates=" in logged
    assert "latency_ms=" in logged
    # Free-text preferences should not be dumped verbatim into logs (EC-SEC-09).
    assert "secret-preference-phrase" not in logged


@pytest.mark.parametrize(
    "bad_payload",
    [
        {},  # EC-IN-01: missing location
        {"location": "   "},  # EC-IN-02: blank location
        {"location": "Indiranagar", "budget": "cheap"},  # EC-IN-06: invalid budget
        {"location": "Indiranagar", "min_rating": 5.5},  # EC-IN-13: rating > 5
        {"location": "Indiranagar", "min_rating": -1.0},  # EC-IN-13: rating < 0
        {"location": "Indiranagar", "top_k": 0},  # EC-IN-17: top_k < 1
        {"location": "Indiranagar", "top_k": 15},  # EC-IN-17: top_k > 10
        {"location": "Indiranagar", "additional_preferences": "x" * 301},  # EC-IN-19
    ],
)
def test_invalid_inputs_return_422(
    repo: RestaurantRepository, settings: Settings, bad_payload: dict[str, Any]
) -> None:
    app = create_app(settings=settings, repository=repo, llm_client=FakeLLMClient([]))

    with TestClient(app) as client:
        resp = client.post("/api/v1/recommendations", json=bad_payload)

    assert resp.status_code == 422
    assert resp.headers.get(REQUEST_ID_HEADER)


def test_malformed_json_and_wrong_content_type_never_500(
    repo: RestaurantRepository, settings: Settings
) -> None:  # EC-IN-22
    app = create_app(settings=settings, repository=repo, llm_client=FakeLLMClient([]))

    with TestClient(app) as client:
        broken = client.post(
            "/api/v1/recommendations",
            content=b"{broken json",
            headers={"Content-Type": "application/json"},
        )
        plain = client.post(
            "/api/v1/recommendations",
            content=b"location=Indiranagar",
            headers={"Content-Type": "text/plain"},
        )

    assert broken.status_code in (415, 422)
    assert plain.status_code in (415, 422)


def test_unknown_location_returns_404_with_suggestions(
    repo: RestaurantRepository, settings: Settings
) -> None:  # EC-COV-01, EC-IN-04
    fake = FakeLLMClient([])
    app = create_app(settings=settings, repository=repo, llm_client=fake)

    with TestClient(app) as client:
        resp = client.post("/api/v1/recommendations", json={"location": "Delhi"})

    assert resp.status_code == 404
    assert resp.headers.get(REQUEST_ID_HEADER)
    body = resp.json()
    assert body["error_code"] == "location_not_found"
    assert body["field"] == "location"
    assert body["requested"] == "Delhi"
    assert body["city"] == "Bangalore"
    assert len(body["suggestions"]) >= 1
    assert fake.calls == []


def test_unknown_cuisine_returns_422_with_suggestions(
    repo: RestaurantRepository, settings: Settings
) -> None:  # EC-COV-05
    fake = FakeLLMClient([])
    app = create_app(settings=settings, repository=repo, llm_client=fake)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/recommendations",
            json={"location": "Indiranagar", "cuisines": ["martian barbecue"]},
        )

    assert resp.status_code == 422
    body = resp.json()
    assert body["error_code"] == "unknown_cuisine"
    assert body["field"] == "cuisines"
    assert len(body["suggestions"]) >= 1
    assert fake.calls == []


def test_no_strict_matches_returns_200_empty_without_relaxation(
    repo: RestaurantRepository, settings: Settings
) -> None:  # EC-FIL-01
    fake = FakeLLMClient([])
    app = create_app(settings=settings, repository=repo, llm_client=fake)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/recommendations",
            json={
                "location": "Basavanagudi",
                "budget": "high",
                "cuisines": ["italian"],
                "min_rating": 4.5,
                "top_k": 3,
            },
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["recommendations"] == []
    assert body["meta"]["source"] == "empty"
    assert body["relaxed_constraints"] == []
    assert body["message"]
    assert fake.calls == []


def test_llm_failure_returns_fallback_results(
    repo: RestaurantRepository, settings: Settings
) -> None:  # EC-FB-01
    fake = FakeLLMClient([LLMError("rate limited", kind="rate_limit", status_code=429)])
    app = create_app(settings=settings, repository=repo, llm_client=fake)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/recommendations",
            json={"location": "Indiranagar", "top_k": 2},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["meta"]["source"] == "fallback"
    assert len(body["recommendations"]) == 2
    assert len(fake.calls) == 1


def test_second_identical_and_normalized_request_served_from_cache(
    repo: RestaurantRepository, settings: Settings
) -> None:  # EC-CA-01, EC-CA-02
    ids = _candidate_ids(repo, settings, cuisines=["north indian", "chinese"])
    fake = FakeLLMClient([_llm_json(ids[0], ids[1])])
    app = create_app(settings=settings, repository=repo, llm_client=fake)

    with TestClient(app) as client:
        first = client.post(
            "/api/v1/recommendations",
            json={
                "location": "Indiranagar",
                "cuisines": ["North Indian", "Chinese"],
                "top_k": 2,
            },
        )
        second = client.post(
            "/api/v1/recommendations",
            json={
                "location": "  indiranagar ",
                "cuisines": ["chinese", "north indian"],
                "top_k": 2,
            },
        )

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["meta"]["cached"] is False
    assert second.json()["meta"]["cached"] is True
    assert second.json()["recommendations"] == first.json()["recommendations"]
    assert len(fake.calls) == 1


def test_fallback_response_not_cached_so_llm_recovers_on_retry(
    repo: RestaurantRepository, settings: Settings
) -> None:  # EC-FB-05
    ids = _candidate_ids(repo, settings)
    fake = FakeLLMClient(
        [
            LLMError("temporary outage", kind="server", status_code=503),
            _llm_json(ids[0], ids[1]),
        ]
    )
    app = create_app(settings=settings, repository=repo, llm_client=fake)

    with TestClient(app) as client:
        first = client.post("/api/v1/recommendations", json={"location": "Indiranagar", "top_k": 2})
        second = client.post(
            "/api/v1/recommendations", json={"location": "Indiranagar", "top_k": 2}
        )

    assert first.json()["meta"]["source"] == "fallback"
    assert second.json()["meta"]["source"] == "llm"
    assert len(fake.calls) == 2


def test_both_llm_and_fallback_failure_returns_503(
    repo: RestaurantRepository, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:  # EC-FB-03
    def _broken_fallback(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("boom inside fallback")

    monkeypatch.setattr("app.services.fallback.rank_candidates", _broken_fallback)
    fake = FakeLLMClient([LLMError("down", kind="timeout")])
    app = create_app(settings=settings, repository=repo, llm_client=fake)

    with TestClient(app) as client:
        resp = client.post("/api/v1/recommendations", json={"location": "Indiranagar", "top_k": 2})

    assert resp.status_code == 503
    body = resp.json()
    assert body["error_code"] == "service_unavailable"
    assert body["request_id"] == resp.headers[REQUEST_ID_HEADER]
    assert "boom inside fallback" not in body["detail"]


def test_unhandled_exception_returns_generic_500_without_stack_trace(
    repo: RestaurantRepository, settings: Settings
) -> None:  # EC-API-03, EC-SEC-08
    class _ExplodingRecommender:
        async def recommend(self, _req: RecommendationRequest) -> Any:
            raise ZeroDivisionError("C:/secret/internal/path.py")

    app = create_app(settings=settings, repository=repo, llm_client=None)
    app.dependency_overrides[get_recommender] = lambda: _ExplodingRecommender()

    with TestClient(app, raise_server_exceptions=False) as client:
        resp = client.post("/api/v1/recommendations", json={"location": "Indiranagar"})

    assert resp.status_code == 500
    body = resp.json()
    assert body["error_code"] == "internal_error"
    assert body["request_id"] == resp.headers[REQUEST_ID_HEADER]
    assert "ZeroDivisionError" not in resp.text
    assert "secret/internal" not in resp.text


def test_wrong_method_and_unknown_route_errors(
    repo: RestaurantRepository, settings: Settings
) -> None:  # EC-API-01, EC-API-02
    app = create_app(settings=settings, repository=repo, llm_client=None)

    with TestClient(app) as client:
        wrong_method = client.get("/api/v1/recommendations")
        unknown = client.get("/api/v1/nonexistent")

    assert wrong_method.status_code == 405
    assert unknown.status_code == 404


def test_cors_allows_configured_origin_and_blocks_others(
    repo: RestaurantRepository, settings: Settings
) -> None:  # EC-API-06
    app = create_app(settings=settings, repository=repo, llm_client=None)

    with TestClient(app) as client:
        allowed = client.options(
            "/api/v1/recommendations",
            headers={
                "Origin": "http://localhost:8501",
                "Access-Control-Request-Method": "POST",
            },
        )
        blocked = client.options(
            "/api/v1/recommendations",
            headers={
                "Origin": "https://evil.example.com",
                "Access-Control-Request-Method": "POST",
            },
        )

    assert allowed.status_code == 200
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:8501"
    assert blocked.headers.get("access-control-allow-origin") is None


def test_metadata_and_health_endpoints(
    repo: RestaurantRepository, settings: Settings
) -> None:
    fake = FakeLLMClient([], model="openai/gpt-oss-120b")
    app = create_app(settings=settings, repository=repo, llm_client=fake)

    with TestClient(app) as client:
        meta_resp = client.get("/api/v1/metadata")
        health_resp = client.get("/api/v1/health")

    assert meta_resp.status_code == 200
    meta = meta_resp.json()
    assert meta["city"] == "Bangalore"
    assert meta["row_count"] == 36
    assert meta["dataset_version"] == "7c8c9d2ea3da"
    assert "Indiranagar" in meta["locations"]
    assert "north indian" in meta["cuisines"]
    assert meta["budget_tiers"]["low"]["max"] == 500
    assert meta["budget_tiers"]["medium"] == {"min": 501, "max": 1200}
    assert meta["rating_range"]["min"] is not None

    assert health_resp.status_code == 200
    health = health_resp.json()
    assert health["status"] == "ok"
    assert health["dataset_loaded"] is True
    assert health["llm_configured"] is True
    assert health["dataset"]["row_count"] == 36
    assert health["llm"]["provider"] == "groq"
    assert health["llm"]["model"] == "openai/gpt-oss-120b"


def test_health_degraded_without_llm_and_unhealthy_without_dataset(
    repo: RestaurantRepository, settings: Settings
) -> None:  # EC-LLM-01, EC-API-04, EC-API-05, EC-PERF-01
    degraded_app = create_app(settings=settings, repository=repo, llm_client=None)
    with TestClient(degraded_app) as client:
        degraded = client.get("/api/v1/health")
    assert degraded.status_code == 200
    assert degraded.json()["status"] == "degraded"
    assert degraded.json()["dataset_loaded"] is True
    assert degraded.json()["llm_configured"] is False

    unloaded_app = create_app(settings=settings, repository=None, llm_client=None)
    with TestClient(unloaded_app) as client:
        unhealthy = client.get("/api/v1/health")
        meta_unloaded = client.get("/api/v1/metadata")

    assert unhealthy.status_code == 503
    assert unhealthy.json()["status"] == "unhealthy"
    assert unhealthy.json()["dataset_loaded"] is False
    assert meta_unloaded.status_code == 503
    assert meta_unloaded.json()["error_code"] == "dataset_unavailable"


def test_startup_fails_clearly_when_dataset_missing(tmp_path: Path) -> None:  # EC-CFG-02
    bad_settings = Settings(
        _env_file=None,
        data_path=tmp_path / "missing.parquet",
        metadata_path=tmp_path / "missing.json",
    )
    app = create_app(settings=bad_settings)

    with pytest.raises(RepositoryLoadError, match="scripts/ingest.py"), TestClient(app):
        pass


def test_openapi_schema_and_docs_include_examples(
    repo: RestaurantRepository, settings: Settings
) -> None:
    app = create_app(settings=settings, repository=repo, llm_client=None)

    with TestClient(app) as client:
        docs_resp = client.get("/docs")
        schema_resp = client.get("/openapi.json")

    assert docs_resp.status_code == 200
    assert schema_resp.status_code == 200
    schema = schema_resp.json()
    paths = schema["paths"]
    assert "/api/v1/recommendations" in paths
    assert "/api/v1/metadata" in paths
    assert "/api/v1/health" in paths

    components = schema["components"]["schemas"]
    assert "examples" in components["RecommendationRequest"]
    assert "examples" in components["RecommendationResponse"]
    assert "examples" in components["MetadataResponse"]
    assert "examples" in components["HealthResponse"]


def test_vercel_entrypoint_serves_api_without_lifespan(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import get_settings
    from app.main import build_default_app

    monkeypatch.setenv("VERCEL", "1")
    get_settings.cache_clear()
    try:
        vercel_app = build_default_app()
    finally:
        get_settings.cache_clear()

    # Calling TestClient without a context manager skips ASGI lifespan, matching
    # serverless adapters that dispatch HTTP scopes directly after cold-start import.
    client = TestClient(vercel_app)
    health_resp = client.get("/api/v1/health")
    meta_resp = client.get("/api/v1/metadata")
    home_resp = client.get("/")
    css_resp = client.get("/styles.css")
    js_resp = client.get("/app.js")
    shelf_resp = client.get("/cuisine_shelf/index.html")

    assert health_resp.status_code == 200
    assert health_resp.json()["dataset_loaded"] is True
    assert meta_resp.status_code == 200
    assert meta_resp.json()["city"] == "Bangalore"
    assert home_resp.status_code == 200
    assert "PlatePick" in home_resp.text
    assert css_resp.status_code == 200
    assert js_resp.status_code == 200
    assert shelf_resp.status_code == 200

