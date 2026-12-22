"""Milestone M2 demo: full recommendation pipeline with the Groq LLM (fallback if no key).

Usage:
    python scripts/demo_recommend.py
    python scripts/demo_recommend.py --location BTM --budget low --cuisine biryani --show-prompt
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from app.config import get_settings
from app.data.repository import RepositoryLoadError, RestaurantRepository
from app.llm.client import build_llm_client
from app.models.request import Budget, RecommendationRequest
from app.services.filtering import LocationNotFoundError, UnknownCuisineError
from app.services.recommender import Recommender


def build_request(argv: list[str] | None) -> tuple[RecommendationRequest, bool]:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--location", default="Indiranagar")
    parser.add_argument("--budget", choices=[b.value for b in Budget], default="medium")
    parser.add_argument(
        "--cuisine",
        action="append",
        dest="cuisines",
        help="Cuisine filter (repeatable; defaults to North Indian if omitted)",
    )
    parser.add_argument("--min-rating", type=float, default=4.0)
    parser.add_argument("--preferences", default="family-friendly")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--show-prompt", action="store_true", help="Print the prompt sent")
    args = parser.parse_args(argv)

    req = RecommendationRequest(
        location=args.location,
        budget=Budget(args.budget),
        cuisines=args.cuisines if args.cuisines is not None else ["North Indian"],
        min_rating=args.min_rating,
        additional_preferences=args.preferences,
        top_k=args.top_k,
    )
    return req, args.show_prompt


async def run(req: RecommendationRequest, show_prompt: bool) -> int:
    settings = get_settings()
    try:
        repo = RestaurantRepository(settings)
    except RepositoryLoadError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    llm = build_llm_client(settings)
    print(
        f"LLM: {settings.llm_provider} / {settings.llm_model}"
        if llm
        else "LLM: not configured (set LLM_API_KEY in .env) - using deterministic fallback"
    )
    recommender = Recommender(repo, settings, llm)

    if show_prompt:
        selection = recommender._engine.select_candidates_detailed(req)
        messages = recommender._prompts.build(
            req,
            selection.candidates,
            resolved_location=selection.resolved_location,
            relaxed_constraints=selection.relaxed_constraints,
        )
        for message in messages:
            print(f"\n----- {message['role']} -----\n{message['content']}")
        print("-" * 40)

    try:
        response = await recommender.recommend(req)
    except (LocationNotFoundError, UnknownCuisineError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    meta = response.meta
    print(
        f"Location: {response.resolved_location} | Source: {meta.source} | "
        f"Model: {meta.model or '-'} | Candidates: {meta.candidates_considered} | "
        f"Latency: {meta.latency_ms} ms"
    )
    for warning in response.warnings:
        print(f"Warning: {warning}")
    for note in response.relaxed_constraints:
        print(f"Relaxed: {note}")
    if response.summary:
        print(f"\nSummary: {response.summary}")
    if response.message:
        print(f"Note: {response.message}")

    print()
    for item in response.recommendations:
        rating = f"{item.rating:.1f}/5 ({item.votes:,} votes)" if item.rating else "Not rated"
        cost = (
            f"₹{item.estimated_cost_for_two:,} for two"
            if item.estimated_cost_for_two
            else "Cost N/A"
        )
        print(f"{item.rank}. {item.name} [{item.location}]")
        print(f"   Cuisine: {item.cuisines} | Rating: {rating} | Cost: {cost}")
        print(f"   Why: {item.explanation}\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    req, show_prompt = build_request(argv)
    return asyncio.run(run(req, show_prompt))


if __name__ == "__main__":
    sys.exit(main())
