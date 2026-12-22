"""Vercel serverless entrypoint: exposes the pre-warmed FastAPI ASGI ``app``."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import FastAPI  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.data.repository import RestaurantRepository  # noqa: E402
from app.llm.client import build_llm_client  # noqa: E402
from app.main import create_app  # noqa: E402


def build_vercel_app() -> FastAPI:
    """Create the ASGI app with dataset & LLM initialized for serverless invocations."""
    cfg = get_settings()
    repo = RestaurantRepository(cfg)
    llm = build_llm_client(cfg)
    return create_app(settings=cfg, repository=repo, llm_client=llm)


app = build_vercel_app()

__all__ = ["app", "build_vercel_app"]
