# Deployment Plan: Vercel

Deploy PlatePick (FastAPI backend + static site in `public/`) to Vercel as a single project served from one domain.

**Status:** the code and config changes in section 4 are implemented (Option B for the static site). Sections 5 onward are manual steps in Vercel.

## 1. Scope

| Component | Deployed to Vercel? | Notes |
|---|---|---|
| FastAPI app (`app/`) | Yes | Python serverless function |
| Static site (`public/`, formerly `frontend/site/`) | Yes | Calls `/api/v1/...` on the same origin, so no URL changes are needed |
| Streamlit UI (`frontend/streamlit_app.py`) | No | Needs a long-running server. Keep it for local use or Streamlit Cloud |
| Dataset (`data/processed/*`) | Yes, bundled | About 1.3 MB; read-only |

## 2. Target architecture

```
Browser ──► Vercel CDN ──► /            -> public/ static site`n                      └──► /api/*       -> app/main.py (FastAPI serverless function)
                                              ├─ reads bundled parquet + metadata.json
                                              └─ calls Groq (LLM) over HTTPS
```

## 3. Prerequisites

- Vercel account, connected to GitHub.
- The project is in <https://github.com/pdoshi29/Agentic-Projects> under `restaurant-recommender/`.
- A Groq API key (<https://console.groq.com/keys>).
- Node.js and the Vercel CLI (`npm i -g vercel`), only if deploying from the command line.

## 4. Code and config changes

### 4.1 Commit the processed dataset

`.gitignore` currently excludes `data/processed/*`. A Vercel build from Git would have no data, and the API would return `dataset_unavailable`.

1. Change `.gitignore`:
   ```
   data/raw/*
   !data/raw/.gitkeep
   data/processed/*
   !data/processed/.gitkeep
   !data/processed/restaurants.parquet
   !data/processed/metadata.json
   ```
2. Commit `data/processed/restaurants.parquet` and `data/processed/metadata.json`.

Do not commit `data/raw/` (the ~570 MB `zomato.csv`). Do not run `scripts/ingest.py` during the Vercel build, because the download is too large and slow.

### 4.2 Entrypoint (zero-config FastAPI)

Vercel auto-detects FastAPI from `app/main.py`, which exposes the module-level ASGI `app`. No `api/` folder, rewrites or `vercel.json` are needed.

An earlier version used `api/index.py` with a `functions` block in `vercel.json`. The build failed with `[unused_function] The pattern "api/index.py" defined in functions doesn't match any Serverless Functions`, because Vercel built `app/main.py` as the FastAPI entrypoint instead. Both were removed.

When the `VERCEL` environment variable is set, `app/main.py` (`build_default_app`) loads the dataset and LLM client at import time. Requests then work even if the serverless adapter does not run the ASGI lifespan, and warm invocations reuse the loaded data.

### 4.3 Function duration

There is no `vercel.json`, so Vercel's default function duration applies. If you need a specific limit, set it in the dashboard (Project, then Settings, then Functions). The LLM timeouts in 4.6 keep requests well under it.

### 4.4 Static site

The site lives in `public/` (moved from `frontend/site/`). On Vercel, files in `public/` are served from the CDN at `/`. `app/main.py` also mounts `public/` (skipping `/api/*`), so local `uvicorn app.main:app` serves the site and the API on one port. A `.vercelignore` keeps tests, docs, scripts, design assets and raw data out of the upload.
### 4.5 Dependencies

Vercel installs from `requirements.txt` (or `pyproject.toml`). Add a `requirements.txt` with only what the API needs:

```
fastapi>=0.110
pydantic>=2.6
pydantic-settings>=2.2
pandas>=2.1
pyarrow>=15.0
openai>=3.0
httpx2>=2.0
rapidfuzz>=3.6
```

`pyproject.toml` `[project].dependencies` is trimmed to the same list, with `streamlit`, `uvicorn`, `httpx` and `huggingface-hub` moved into optional groups (`ui`, `ingest`, `dev`) so `pip install -e ".[dev]"` still installs everything locally while Vercel never bundles Streamlit.

### 4.6 Timeouts and LLM settings

The defaults (`LLM_TOTAL_TIMEOUT_SECONDS=30`, `LLM_MAX_RETRIES=2`) can approach the function time limit. Use shorter values in production, with the function limit above them:

```
LLM_TIMEOUT_SECONDS=15
LLM_TOTAL_TIMEOUT_SECONDS=25
LLM_MAX_RETRIES=1
```

If Groq is slow or fails, the app already falls back to deterministic ranking (`Source: fallback`).

### 4.7 CORS

The site and API share an origin, so CORS is not required. Set `CORS_ORIGINS` to the production URL, for example `["https://<project>.vercel.app"]`.

## 5. Environment variables (Vercel dashboard)

Add under Project, then Settings, then Environment Variables, for Production and Preview:

| Name | Value |
|---|---|
| `LLM_PROVIDER` | `groq` |
| `LLM_MODEL` | `openai/gpt-oss-120b` (or `openai/gpt-oss-20b` for lower latency) |
| `LLM_API_KEY` | your Groq key (mark as sensitive) |
| `LLM_TIMEOUT_SECONDS` | `15` |
| `LLM_TOTAL_TIMEOUT_SECONDS` | `25` |
| `LLM_MAX_RETRIES` | `1` |
| `CORS_ORIGINS` | `["https://<project>.vercel.app"]` |
| `LOG_LEVEL` | `INFO` |

`.env` is never deployed. Leave the data paths at their defaults.

## 6. Deployment steps

**Via Git (recommended)**
1. Push the changes from section 4 to `main`.
2. In Vercel, choose Add New, then Project, and import `pdoshi29/Agentic-Projects`.
3. Set **Root Directory** to `restaurant-recommender`.
4. Framework preset: **FastAPI** (auto-detected) or **Other**. Leave the build and output settings at their defaults.
5. Add the environment variables from section 5.
6. Click Deploy. Every later push to `main` redeploys; other branches get preview URLs.

**Via CLI**
```powershell
cd restaurant-recommender
vercel login
vercel link
vercel env add LLM_API_KEY production
vercel --prod
```

## 7. Verification checklist

Replace `$URL` with the deployment URL.

- [ ] `GET $URL/api/v1/health` returns healthy, with the dataset loaded and the LLM configured.
- [ ] `GET $URL/api/v1/metadata` returns Bangalore locations and cuisines.
- [ ] `POST $URL/api/v1/recommendations` with a valid body returns results with `Source: llm`.
- [ ] The same request with the key removed (in a preview) returns `Source: fallback`.
- [ ] The site at `$URL/` loads the fonts and CSS, fills the dropdowns, and shows recommendations.
- [ ] An unknown location returns the `location_not_found` error with suggestions.
- [ ] `.env` and `data/raw/` do not appear in the deployment's source view.

## 8. Known limitations and risks

| Risk | Impact | Mitigation |
|---|---|---|
| Cold starts load pandas, pyarrow and the parquet file | First request takes a few seconds | Accept it; keep the dependency list minimal |
| `ResponseCache` is in-memory per instance | Cache hits are lost between instances and cold starts | Acceptable for now; use Vercel KV or Upstash Redis later if needed |
| LLM latency near the function time limit | Timeouts on the Hobby plan | Shorter LLM timeouts, a smaller model, the built-in fallback |
| Function bundle over 250 MB | Build fails | Trim dependencies; exclude tests and docs with `excludeFiles` |
| Groq rate limits | Falls back to deterministic ranking | Monitor logs; upgrade the Groq tier if needed |
| Dataset updates | Require a redeploy | Re-run `scripts/ingest.py` locally, commit the new files, push |
| Streamlit UI not deployed | Only the static site is public | Host Streamlit separately if needed |

## 9. Rollback

- In the Vercel dashboard, open Deployments, pick the last good deployment, and choose Promote to Production (or Instant Rollback).
- If the key leaked or was misused, rotate it in the Groq console and update `LLM_API_KEY` in Vercel, then redeploy.

## 10. Follow-ups (optional)

- Add a custom domain.
- Add a `/api/v1/health` check to CI (`pytest` already covers the app).
- Add rate limiting on `/api/v1/recommendations` to protect LLM usage and cost.

## 11. Streamlit UI on Streamlit Community Cloud, embedded in the Vercel URL

The Vercel URL shows the Streamlit UI (the one that runs on port 8501 locally) by embedding it. The Streamlit app is hosted on Streamlit Community Cloud and calls the Vercel API.

```
Browser -> https://<project>.vercel.app/  (public/index.html, full-screen iframe)
              |-> https://<app>.streamlit.app/?embed=true  (Streamlit UI)
                      |-> https://<project>.vercel.app/api/v1/...  (FastAPI on Vercel)
```

The previous static site is still served at `/classic.html`.

### 11.1 Deploy the Streamlit app

1. Go to <https://share.streamlit.io> and sign in with GitHub.
2. Create an app from `pdoshi29/Agentic-Projects`, branch `main`, main file `restaurant-recommender/frontend/streamlit_app.py`.
3. Under Advanced settings, choose Python 3.11 or newer and add this secret:
   ```
   API_BASE_URL = "https://<project>.vercel.app"
   ```
   Top-level Streamlit secrets are exposed as environment variables, which is how `api_base_url()` reads it.
4. Dependencies come from `restaurant-recommender/frontend/requirements.txt` (streamlit and httpx only).
5. Deploy and note the app URL, for example `https://platepick.streamlit.app`.

### 11.2 Theme

Streamlit Cloud reads `.streamlit/config.toml` from the repository root, not from `restaurant-recommender/.streamlit/`. To keep the dark theme, a copy of `restaurant-recommender/.streamlit/config.toml` is committed at the root of `Agentic-Projects` as `.streamlit/config.toml`. Keep the two files in sync.

### 11.3 Connect the Vercel page

1. In `public/index.html`, set `STREAMLIT_URL` to the Streamlit app URL.
2. Commit and push; Vercel redeploys. Test first with `https://<project>.vercel.app/?app=https://<app>.streamlit.app`.

### 11.4 Checks and caveats

- The API must be reachable from Streamlit Cloud. If Vercel Deployment Protection is enabled for the production domain, the Streamlit app's requests get a 401. Turn it off for production, or use the public production URL.
- Streamlit Community Cloud puts idle apps to sleep. The first visit after a quiet period can take about 30 seconds.
- Some browsers restrict third-party content in iframes. Use the "Open full page" link in the corner if the embedded view does not load.
- The Streamlit request timeout is 45 s, above the 25 s LLM timeout used on Vercel, so the API's fallback can finish first.
