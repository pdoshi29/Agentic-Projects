# Deployment Plan: Vercel (Single-URL Full-Stack)

Deploy PlatePick (FastAPI backend + the port-8501 PlatePick web UI in `public/`) to **Vercel only** as a single project served from one `vercel.app` URL. No Streamlit Cloud or second service is needed.

## 1. Architecture

```
Browser ──► https://<project>.vercel.app/
              ├─ /                       -> public/index.html (PlatePick dark UI + 3D cuisine shelf)
              ├─ /styles.css, /app.js    -> public/ static assets on Vercel CDN
              ├─ /cuisine_shelf/*        -> Three.js interactive 7-cuisine shelf
              └─ /api/v1/*               -> app/main.py (FastAPI serverless function)
                                              ├─ reads bundled parquet + metadata.json
                                              └─ calls Groq (LLM) over HTTPS (with deterministic fallback)
```

## 2. Key configuration in the repo

1. **`vercel.json`:** Explicitly sets `"framework": "fastapi"` so Vercel builds `app/main.py` as the FastAPI serverless function even if the Vercel dashboard Framework Preset was previously set to `Other`, without any `"functions"` glob that could fail with `[unused_function]`.
2. **Bundled dataset (`data/processed/*` and `app/data/processed/*`):** Both `restaurants.parquet` and `metadata.json` (~1.3 MB) are tracked in Git and also placed inside `app/data/processed/` (and `pyproject.toml` package-data) so `@vercel/python` always bundles them with the function.
3. **Resilient cold start (`app/main.py` & `app/config.py`):**
   - `build_default_app()` loads the dataset and LLM client eagerly when `VERCEL=1` and logs cold-start exceptions instead of crashing module import, ensuring `/api/v1/health` always returns JSON.
   - `CORS_ORIGINS` accepts either JSON (`["https://..."]`) or a plain comma-separated URL string (`https://...`).
   - Vercel-safe LLM timeouts (`15s` per request, `25s` total, `1` retry) apply automatically when `VERCEL=1`.
4. **Port-8501 UI in `public/`:** `public/index.html`, `public/styles.css`, `public/app.js`, `public/font.css`, and `public/cuisine_shelf/` implement the full PlatePick design (hero, searchable neighbourhood & multi-cuisine filters, presets, 3D Three.js cuisine shelf, asymmetric trending grid, AI summary, result cards, and suggestion chips) calling same-origin `/api/v1/metadata` and `/api/v1/recommendations`.
5. **Slim dependencies (`requirements.txt` & `pyproject.toml`):** Runtime dependencies omit `streamlit`, `uvicorn`, and `huggingface-hub` so the function stays well below Vercel's 250 MB unzipped limit. Local `pip install -e ".[dev]"` still installs Streamlit for local `streamlit run frontend/streamlit_app.py`.

## 3. Vercel Dashboard Settings

1. **Project → Settings → General:**
   - **Root Directory:** `restaurant-recommender`
   - **Framework Preset:** **FastAPI** (also enforced by `vercel.json`)
   - **Build & Output Settings:** leave all overrides **OFF** (default)
2. **Project → Settings → Environment Variables** (Production & Preview):
   - `LLM_API_KEY` = your Groq key (`gsk_...`, mark Sensitive)
   - `LLM_PROVIDER` = `groq`
   - `LLM_MODEL` = `openai/gpt-oss-120b` (or `openai/gpt-oss-20b` for lower latency)
3. **Project → Settings → Deployment Protection:**
   - Share your **Production** domain (`https://<project>.vercel.app`), which is public by default. (Preview `*-git-*.vercel.app` URLs have Vercel Authentication enabled unless turned off.)

## 4. Verification Checklist

- [ ] `https://<project>.vercel.app/api/v1/health` returns JSON with `"dataset_loaded": true`.
- [ ] `https://<project>.vercel.app/api/v1/metadata` returns JSON with 93 Bangalore locations and 107 cuisines.
- [ ] `https://<project>.vercel.app/` loads the full dark PlatePick UI, 3D cuisine shelf, trending grid, and returns recommendations on search.
