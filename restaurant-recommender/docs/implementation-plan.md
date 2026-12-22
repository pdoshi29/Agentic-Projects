# Implementation Plan: AI-Powered Restaurant Recommendation System

This plan breaks the build into phases, based on [ProblemStatement.md](./ProblemStatement.md) and [Architecture.md](./Architecture.md). Each phase lists its goal, tasks, files, deliverables, and the checks that must pass before moving on ("exit criteria").

Effort estimates assume one developer working part-time and are only a guide.

---

## Overview

| Phase | Name | Goal | Est. effort | Depends on |
|---|---|---|---|---|
| 0 | Project Setup | Repository, tooling, configuration skeleton | 0.5 day | — |
| 1 | Data Ingestion | Clean, deduplicated dataset saved locally | 1–1.5 days | 0 |
| 2 | Core Recommendation Logic | Filtering, scoring, relaxation, fallback without an LLM | 1.5–2 days | 1 |
| 3 | LLM Integration | Prompting, Groq LLM client, parsing and grounding | 1.5–2 days | 2 |
| 4 | Backend API | FastAPI endpoints, validation, caching, errors | 1–1.5 days | 2, 3 |
| 5 | Frontend | Streamlit UI that shows recommendations | 1–1.5 days | 4 |
| 6 | Hardening and Deployment | Logging, security, evaluation, Docker, docs | 1.5–2 days | 4, 5 |

```mermaid
flowchart LR
    P0["Phase 0<br/>Project Setup"] --> P1["Phase 1<br/>Data Ingestion"]
    P1 --> P2["Phase 2<br/>Core Logic"]
    P2 --> P3["Phase 3<br/>LLM Integration"]
    P2 --> P4["Phase 4<br/>Backend API"]
    P3 --> P4
    P4 --> P5["Phase 5<br/>Frontend"]
    P4 --> P6["Phase 6<br/>Hardening & Deployment"]
    P5 --> P6
```

**Milestones**

- **M1, end of Phase 2:** the system returns sensible recommendations for any valid input with no LLM involved (fallback mode).
- **M2, end of Phase 4:** the full API returns LLM-ranked, explained, grounded recommendations.
- **M3, end of Phase 5:** a user can get recommendations end to end through the UI. This meets the problem statement.
- **M4, end of Phase 6:** the system is tested, observable, containerized, and documented.

---

## Phase 0: Project Setup

**Goal:** a working repository skeleton that every later phase builds on.

### Tasks

1. Create the `restaurant-recommender/` folder layout from Architecture Section 9 (`app/`, `scripts/`, `frontend/`, `data/`, `tests/`, `docs/`).
2. Initialize git with a `.gitignore` that covers `.env`, `.venv/`, `__pycache__/`, `data/raw/`, and `data/processed/`.
3. Create `pyproject.toml` with Python 3.11+ and dependencies:
   - Runtime: `fastapi`, `uvicorn[standard]`, `pydantic>=2`, `pydantic-settings`, `pandas`, `pyarrow`, `datasets`, `openai`, `httpx`, `rapidfuzz`, `streamlit`.
   - Development: `pytest`, `pytest-asyncio`, `ruff`, `mypy`.
4. Set up a virtual environment (`uv venv` or `python -m venv .venv`) and install dependencies.
5. Add `app/config.py` with a `Settings` class (pydantic-settings) holding every variable from Architecture Section 10, and a matching `.env.example`.
6. Configure `ruff` and `mypy` in `pyproject.toml`.
7. Move `ProblemStatement.md`, `Architecture.md`, and this plan into `docs/`.

### Deliverables

- Repository skeleton with empty `__init__.py` files.
- `pyproject.toml`, `.env.example`, `.gitignore`, `app/config.py`.

### Exit criteria

- `pip install -e .` (or `uv sync`) succeeds.
- `ruff check .` and `pytest` run without errors (no tests yet is fine).
- `python -c "from app.config import Settings; Settings()"` loads values from `.env`.

---

## Phase 1: Data Ingestion and Preprocessing

**Goal:** turn the raw Hugging Face dataset into a clean, deduplicated Parquet file plus metadata (Architecture Section 4.1).

### Tasks

1. **Explore the dataset** in a notebook or script:
   - Load `ManikaSaini/zomato-restaurant-recommendation` with `datasets.load_dataset`.
   - Confirm actual column names, row count, null counts, and value formats for `rate`, `approx_cost(for two people)`, `cuisines`, `location`, and `listed_in(city)`.
   - **Confirm city coverage.** The architecture assumes the data covers Bangalore localities only. Record the real list of locations and cities, since it determines what the UI can offer.
2. **Write `scripts/ingest.py`** with small, testable functions:
   - `load_raw() -> DataFrame`
   - `parse_rating(value) -> float | None` (handles `"4.1/5"`, `"NEW"`, `"-"`, nulls)
   - `parse_cost(value) -> int | None` (handles `"1,200"`)
   - `parse_cuisines(value) -> list[str]`
   - `to_bool(value) -> bool`
   - `deduplicate(df) -> DataFrame` (group by `name` + `address`, merge `listed_in(type)` into `listing_types`)
   - `derive_features(df) -> DataFrame` (`budget_tier`, `tags`, `popularity_score`, `restaurant_id`)
   - `validate(df) -> DataFrame` (drop rows without name, location, or cuisines, and log how many were dropped)
   - `write_outputs(df)` writes `data/processed/restaurants.parquet` and `metadata.json`
3. **Define the tag rules** in one place (for example a dictionary in `scripts/ingest.py` or `app/services/preferences.py`) so ingestion and filtering use the same vocabulary.
4. **Generate `metadata.json`** containing row count, build timestamp, dataset version, sorted distinct locations, sorted distinct cuisines, and budget tier thresholds.
5. **Create a test fixture**: a small `tests/fixtures/sample_restaurants.parquet` (about 30–50 rows covering several locations, cuisines, budgets, and missing ratings).

### Tests

`tests/unit/test_ingest_cleaning.py`:

- Rating parsing: `"4.1/5"` gives `4.1`; `"NEW"`, `"-"`, and empty give `None`.
- Cost parsing: `"1,200"` gives `1200`; invalid input gives `None`.
- Cuisine splitting and normalization.
- Deduplication merges repeated restaurants and keeps all listing types.
- Budget tier boundaries at 500 and 1200.
- `restaurant_id` is stable across runs.

### Deliverables

- `scripts/ingest.py`
- `data/processed/restaurants.parquet` and `data/processed/metadata.json`
- `tests/fixtures/sample_restaurants.parquet`
- A short note in the README listing confirmed columns and location coverage

### Exit criteria

- `python scripts/ingest.py` runs end to end and prints a summary (raw rows, dropped rows, final rows, distinct locations, distinct cuisines).
- No duplicate `restaurant_id` values in the output.
- All ingestion unit tests pass.

---

## Phase 2: Core Recommendation Logic (No LLM)

**Goal:** a working recommendation pipeline that uses only deterministic rules. This later becomes the fallback path and the candidate generator for the LLM (Architecture Sections 4.2–4.4, 4.9).

### Tasks

1. **Models** (`app/models/`):
   - `restaurant.py`: `Restaurant` model matching the processed columns.
   - `request.py`: `Budget` enum and `RecommendationRequest` with the field limits from Architecture Section 4.3.
   - `response.py`: `RecommendationItem`, `Meta`, `RecommendationResponse`.
2. **Repository** (`app/data/repository.py`):
   - Load the Parquet file once and keep it in memory.
   - Implement `get_all()`, `get_locations()`, `get_cuisines()`, `get_by_ids(ids)`, and `get_metadata()`.
3. **Input normalization**:
   - Case-insensitive location matching with `rapidfuzz` and "did you mean" suggestions.
   - Cuisine normalization against the known vocabulary.
4. **Preference mapping** (`app/services/preferences.py`):
   - Map free-text phrases (for example "family", "quick", "buffet", "delivery") to tags.
5. **Filtering and scoring** (`app/services/filtering.py`):
   - Hard filters: location, minimum rating, budget tier, cuisine (any match).
   - Score: `0.5 * normalized_rating + 0.3 * popularity_score + 0.2 * tag_match_ratio`, with weights from config.
   - Progressive relaxation when fewer than `top_k` match: widen budget by one tier, then lower minimum rating by 0.5, then drop the cuisine filter. Record each relaxation applied.
   - `select_candidates(req) -> (list[Candidate], list[str])` returns the top N (default 20) candidates and the relaxations.
6. **Fallback ranker** (`app/services/fallback.py`):
   - Take the top `top_k` by score.
   - Build template explanations, for example "Rated 4.3 with 1,200+ votes, serves North Indian and Chinese, about ₹800 for two."
7. **Formatter** (`app/services/formatter.py`):
   - Build `RecommendationResponse` objects for LLM results, fallback results, and the empty case.

### Tests

`tests/unit/test_filtering.py` (using the fixture dataset):

- Each hard filter on its own and combined.
- Null ratings are excluded when `min_rating > 0`.
- Results are ordered by score.
- Relaxation runs in the right order and is recorded.
- No matches after all relaxations returns an empty list.
- Unknown location returns suggestions.

### Deliverables

- Models, repository, preferences, filtering, fallback, and formatter modules.
- A small script or test that prints fallback recommendations for a sample request.

### Exit criteria

- **Milestone M1:** for a sample request (for example location "Indiranagar", budget "medium", cuisine "North Indian", minimum rating 4.0), the pipeline returns sensible ranked results with template explanations.
- All Phase 2 unit tests pass.

---

## Phase 3: LLM Integration

**Goal:** use the LLM to rank candidates and write explanations, while keeping results grounded in the dataset (Architecture Sections 4.5–4.7 and 6).

**LLM provider: Groq.** Groq exposes an OpenAI-compatible API, so the client is built on the `openai` SDK with a custom base URL. No Groq-specific SDK is needed, and switching providers later only requires config changes.

| Setting | Value |
|---|---|
| `LLM_PROVIDER` | `groq` |
| `LLM_BASE_URL` | `https://api.groq.com/openai/v1` (used automatically when the provider is `groq` and no base URL is set) |
| `LLM_API_KEY` | A Groq API key from the [Groq console](https://console.groq.com/keys) |
| `LLM_MODEL` | `openai/gpt-oss-120b` (stronger reasoning, ranking, and explanations). `openai/gpt-oss-20b` or `llama-3.1-8b-instant` are faster, smaller alternatives. Check the Groq console for currently available models before starting. |
| `LLM_TEMPERATURE` | `0.3` |

### Tasks

0. **Configure Groq** (`app/config.py`, `.env.example`, `.env`):
   - Default `LLM_BASE_URL` to the Groq endpoint when `LLM_PROVIDER=groq` and no base URL is set.
   - Update `.env.example` to `LLM_PROVIDER=groq` and `LLM_MODEL=openai/gpt-oss-120b`.
   - Put the real key in `.env` (never committed) and confirm it is masked in logs and `repr` output.
   - Extend the settings tests: Groq gets the default base URL, an explicit `LLM_BASE_URL` overrides it, and `llm_enabled` is false without a key.
1. **Prompt templates** (`app/llm/prompts/v1/`):
   - `system.txt` and `user.txt`, taken from Architecture Sections 6.1 and 6.2.
   - Add a `PROMPT_VERSION` constant used in the cache key.
2. **Prompt builder** (`app/llm/prompt_builder.py`):
   - Serialize candidates as compact JSON lines with only these fields: id, name, cuisines, rating, votes, cost for two, type, tags, popular dishes.
   - Wrap the user's free text in delimiters and label it as data.
   - Keep the prompt within about 2–4K tokens; truncate long fields such as `dish_liked`.
3. **LLM client** (`app/llm/client.py`):
   - `LLMClient` protocol with `async complete(messages, response_schema) -> str`.
   - `OpenAICompatibleClient` using `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`, and `LLM_TEMPERATURE`. Groq is the provider used and tested; the same class also works with other OpenAI-compatible endpoints (OpenAI, Together, Ollama) through config alone.
   - JSON mode: send `response_format={"type": "json_object"}` to Groq, and keep the "respond with JSON only" instruction in the system prompt (JSON mode requires the word "JSON" to appear in the messages). If a model rejects JSON mode, retry once without it and rely on the parser.
   - Timeout (`LLM_TIMEOUT_SECONDS`) and up to 2 retries with exponential backoff on rate-limit (`429`) and server errors, honoring the `Retry-After` header. Groq's free tier has tight per-minute request and token limits, so a `429` is an expected case that ends in the fallback, not a crash.
   - Set `max_completion_tokens` (`LLM_MAX_TOKENS=4096`) high enough to cover reasoning tokens on `openai/gpt-oss-120b` plus `top_k` explanations and a summary so responses are not cut off.
   - Raise a single `LLMError` type for all failures.
   - `FakeLLMClient` for tests, returning scripted responses or errors.
4. **Parser and validator** (`app/llm/parser.py`):
   - Parse JSON into `LLMOutput` / `LLMRecommendation` models.
   - On invalid JSON, send one "fix your JSON" repair request; if it fails again, raise `LLMError`.
   - Grounding: drop IDs not in the candidate set, remove duplicates, cap at `top_k`, and re-number ranks.
   - Raise `LLMError` if no grounded recommendations remain.
   - Fill in name, cuisines, rating, cost, and tags from the repository, never from LLM text.
5. **Orchestrator** (`app/services/recommender.py`):
   - Wire the pipeline as in Architecture Section 9: candidates, prompt, LLM, parse and ground, format; on `LLMError`, use the fallback.
   - Set `meta.source` to `llm` or `fallback`, and record model name, candidate count, and latency.
6. **Manual prompt tuning**: run 5–10 real queries against Groq (with `openai/gpt-oss-120b`) and adjust wording until explanations are specific, accurate, and 1–2 sentences long. If latency or rate limits are a problem, compare against `openai/gpt-oss-20b` (or `LLM_REASONING_EFFORT=low`) and record which model is the default and why.

### Tests

- `tests/unit/test_prompt_builder.py`: snapshot of a rendered prompt; free text is delimited; candidate fields are limited.
- `tests/unit/test_parser.py`: valid JSON; malformed JSON then successful repair; malformed twice; invented IDs removed; duplicate ranks; more than `top_k` results; empty result after grounding.
- Orchestrator tests with `FakeLLMClient`: success path gives `source = llm`; timeout or error gives `source = fallback`.
- `tests/unit/test_llm_client.py` with a mocked HTTP transport (no network): requests go to the Groq base URL with the model, temperature, and JSON mode; `429` is retried and then raises `LLMError`; `401` and `404` are not retried; a JSON-mode rejection is retried once without it; the API key never appears in error messages.
- Optional live test (skipped unless a Groq key is set, for example `pytest -m live`): one real request returns valid, grounded JSON.

### Deliverables

- Groq configuration, prompt templates, prompt builder, LLM client (real and fake), parser, orchestrator.

### Exit criteria

- With a real Groq API key, a sample request returns LLM-ranked recommendations whose IDs all exist in the candidate set, with `meta.model` showing the Groq model used.
- With the LLM disabled or failing, the same request returns fallback results without raising an error.
- All Phase 3 tests pass without network access (using `FakeLLMClient`).

---

## Phase 4: Backend API

**Goal:** expose the pipeline through FastAPI with validation, caching, and clear errors (Architecture Sections 4.10 and 7).

### Tasks

1. **App setup** (`app/main.py`):
   - App factory that loads settings, the repository, and the LLM client at startup.
   - Dependency injection in `app/api/dependencies.py` so tests can swap in fakes.
   - CORS limited to the frontend origin.
2. **Endpoints**:
   - `POST /api/v1/recommendations` in `routes_recommend.py`.
   - `GET /api/v1/metadata` and `GET /api/v1/health` in `routes_meta.py`.
3. **Error handling**:
   - `422` for invalid input (built into FastAPI/Pydantic).
   - `404` for a location not covered by the dataset, with the closest suggestions in the body.
   - `200` with an empty list and a helpful message when nothing matches after relaxation.
   - `503` only if both the LLM and the fallback fail.
4. **Caching** (`app/services/cache.py`):
   - In-memory LRU cache with a time-to-live (`CACHE_TTL_SECONDS`).
   - Key: hash of the normalized request + dataset version + prompt version.
5. **Request IDs and basic logging**: attach a request ID to each request and log filters, candidate count, source, and latency.
6. **API docs**: check that `/docs` shows correct request and response schemas with examples.

### Tests

`tests/integration/test_api.py` using `httpx` / FastAPI `TestClient` and `FakeLLMClient`:

- Valid request returns `200` with the documented response shape.
- Invalid rating or budget returns `422`.
- Unknown location returns `404` with suggestions.
- No matches returns `200` with an empty list and relaxation notes.
- LLM failure returns fallback results with `meta.source = "fallback"`.
- Second identical request is served from the cache (the fake LLM is called only once).
- `/metadata` and `/health` return expected fields.

### Deliverables

- Working FastAPI service with three endpoints, caching, and error handling.

### Exit criteria

- **Milestone M2:** `uvicorn app.main:app --reload` starts, and `POST /api/v1/recommendations` returns LLM-ranked, explained, grounded results.
- Typical uncached response time is under 5 seconds; cached responses are near-instant.
- All integration tests pass.

---

## Phase 5: Frontend (Streamlit)

**Goal:** a simple, clear UI that collects preferences and shows recommendations (Problem Statement "Output Display", Architecture Section 4.11).

### Tasks

1. **Setup** (`frontend/streamlit_app.py`):
   - Read the API base URL from an environment variable.
   - Call `GET /api/v1/metadata` on load and cache the result.
2. **Input form** in the sidebar:
   - Location dropdown (from metadata).
   - Budget: low / medium / high.
   - Cuisine multi-select (from metadata).
   - Minimum rating slider (0–5, step 0.5).
   - Text box for additional preferences (max 300 characters).
   - Number of results (1–10, default 5).
   - "Get Recommendations" button.
3. **Results display**:
   - AI summary at the top when present.
   - One card per restaurant showing rank, name, cuisine, rating, estimated cost for two, and the AI explanation (the five fields required by the problem statement), plus badges for delivery and table booking.
   - Notice when constraints were relaxed (listing what changed).
   - Notice when fallback mode was used.
4. **States**: loading spinner during the request; friendly messages for no results, unknown location, and API errors.

### Tests

- Manual test checklist covering each input, each notice, and each error state.
- Optional: a small test of the API-calling helper with a mocked HTTP response.

### Deliverables

- `frontend/streamlit_app.py`.

### Exit criteria

- **Milestone M3:** with the API running, `streamlit run frontend/streamlit_app.py` lets a user enter preferences and see ranked recommendations with all required fields and explanations.
- Relaxation, fallback, empty, and error states all display correctly.

---

## Phase 6: Hardening, Evaluation, and Deployment

**Goal:** make the system reliable, measurable, secure, and easy to run (Architecture Sections 11–13).

### Tasks

1. **Observability**:
   - Structured JSON logs per request: request ID, filters, candidate count, model, token usage, latency, source.
2. **Security**:
   - Rate limiting on the recommendations endpoint (for example `slowapi`).
   - Confirm API keys are only read from environment variables and never logged.
   - Confirm input length limits and prompt delimiting are in place.
3. **LLM evaluation set** (`tests/eval/`):
   - 15–25 benchmark queries covering different locations, budgets, cuisines, and free-text preferences.
   - Automated checks: every recommendation satisfies the hard filters (or a recorded relaxation), and every ID exists in the dataset.
   - Manual or LLM-judge review of explanation quality.
   - Run whenever the prompt or model changes.
4. **Containerization**:
   - `Dockerfile` for the API (dataset built during the image build or mounted as a read-only volume).
   - `Dockerfile` (or a second stage) for the Streamlit frontend.
   - `docker-compose.yml` with the API, frontend, and optional Redis.
5. **Optional Redis cache**: implement a Redis cache backend behind the same interface, enabled through config.
6. **Continuous integration**: run `ruff`, `mypy`, and `pytest` on each push.
7. **Documentation**:
   - `README.md` with setup, ingestion, running locally, running with Docker, configuration, and known limitations (for example dataset location coverage).
   - Keep `Architecture.md` up to date with any design changes made during the build.
8. **Deploy** to a host such as Render, Railway, Fly.io, or a cloud VM.

### Deliverables

- Logging, rate limiting, evaluation set, Docker files, CI configuration, README, and a deployed instance.

### Exit criteria

- **Milestone M4:** `docker compose up` starts the full system from a clean checkout.
- Evaluation set shows 100% constraint compliance and 100% grounding.
- CI passes on the main branch.
- README lets a new developer run the project in under 15 minutes.

---

## Requirement Traceability

How each part of the problem statement is covered:

| Problem statement requirement | Phase | Main modules |
|---|---|---|
| Load and preprocess the Zomato dataset | 1 | `scripts/ingest.py` |
| Extract name, location, cuisine, cost, rating | 1 | `scripts/ingest.py`, `app/models/restaurant.py` |
| Collect location, budget, cuisine, minimum rating, extra preferences | 4, 5 | `app/models/request.py`, `frontend/streamlit_app.py` |
| Filter data based on user input | 2 | `app/services/filtering.py` |
| Pass structured results into an LLM prompt | 3 | `app/llm/prompt_builder.py` |
| LLM ranks restaurants | 3 | `app/llm/client.py`, `app/llm/parser.py` |
| LLM explains why each fits | 3 | `app/llm/prompts/v1/`, `app/llm/parser.py` |
| Optional summary of choices | 3, 5 | `LLMOutput.summary`, frontend summary block |
| Show name, cuisine, rating, estimated cost, AI explanation | 5 | `frontend/streamlit_app.py` |

---

## Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Dataset covers only Bangalore, while the problem statement mentions other cities | Users cannot search other cities | Offer only locations found in the data; return a clear "no coverage" message; note it in the README |
| Dataset columns or formats differ from what the architecture assumes | Ingestion breaks | Phase 1 starts with exploring the data; parsing functions are small and tested |
| LLM invents restaurants or facts | Wrong information shown to users | LLM only returns IDs and explanations; grounding check; facts re-read from the dataset |
| LLM is slow, rate-limited, or down | Poor experience | Timeouts, retries, caching, and the deterministic fallback |
| Groq free-tier rate limits (requests or tokens per minute) hit during testing or demos | `429` errors, many fallback responses | Retry with `Retry-After`, cache identical requests, keep prompts small, switch to `llama-3.1-8b-instant` or a paid tier if needed |
| Groq model is renamed or retired | `404` errors, all requests fall back | Model name comes from `LLM_MODEL`, so it is a config change; `/health` and logs show the failing model |
| LLM costs grow | Budget overrun | Small candidate lists, a cheap default model, caching |
| Prompt injection through the free-text box | Manipulated output | Length limit, delimiting, explicit instruction to treat it as data, grounding check |
| Too few matches for strict filters | Empty results | Progressive relaxation, with the changes shown to the user |

---

## Definition of Done

The project is complete when:

- A user can enter location, budget, cuisine, minimum rating, and extra preferences in the UI and receive ranked recommendations.
- Each recommendation shows the restaurant name, cuisine, rating, estimated cost, and an AI-generated explanation.
- Every recommended restaurant exists in the dataset and meets the user's filters, or the UI clearly states which filters were relaxed.
- The system still returns useful results when the LLM is unavailable.
- Unit, integration, and evaluation checks pass, and the system runs with `docker compose up`.
