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
Browser ──► Vercel CDN ──► /            -> public/ static site
                      └──► /api/*       -> api/index.py (FastAPI serverless function)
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

### 4.2 Serverless entrypoint

Create `api/index.py`:

```python
from app.main import app  # Vercel detects the ASGI `app` object
```

### 4.3 `vercel.json`

```json
{
  "$schema": "https://openapi.vercel.sh/vercel.json",
  "buildCommand": "",
  "outputDirectory": "public",
  "rewrites": [{ "source": "/api/(.*)", "destination": "/api/index" }],
  "functions": {
    "api/index.py": {
      "maxDuration": 60,
      "includeFiles": "{app/**,data/processed/**}",
      "excludeFiles": "{tests/**,docs/**,scripts/**,frontend/**,public/**,stitch_zomato_ai_picks/**,.taste-skill/**,data/raw/**}"
    }
  }
}
```

- `includeFiles` makes sure the `app/` package, the prompt templates in `app/llm/prompts/`, and the dataset are packaged with the function.
- `maxDuration: 60` is the Hobby plan maximum. Check current limits in the Vercel dashboard.

### 4.4 Static site

Option A (simplest): leave `app.mount("/", StaticFiles(...))` in `app/main.py`. FastAPI serves the site and the API, and the function handles all routes.

Option B (recommended): serve the site from the CDN.
1. Move or copy `frontend/site/*` to `public/`.
2. Keep the `/api/*` rewrite only.

Implemented: the site now lives in `public/`. `app/main.py` mounts `public/` when it exists, so local `uvicorn app.main:app` still serves the site. On Vercel, `public/` is excluded from the function bundle and served by the CDN. A `.vercelignore` keeps tests, docs, scripts, design assets and raw data out of the upload.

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
4. Framework preset: **Other**. Leave the build command empty.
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
- Add the `api/index.py` import and a `/api/v1/health` check to CI (`pytest` already covers the app).
- Add rate limiting on `/api/v1/recommendations` to protect LLM usage and cost.
