"""Milestone M1 demo: run the deterministic Phase 2 recommendation pipeline (no LLM).

Usage:
    python scripts/demo_fallback.py
    python scripts/demo_fallback.py --location BTM --budget low --cuisine biryani --min-rating 4.0
"""

from __future__ import annotations

import argparse
import sys
import time

from app.config import get_settings
from app.data.repository import RepositoryLoadError, RestaurantRepository
from app.models.request import Budget, RecommendationRequest
from app.services import fallback
from app.services.filtering import (
    FilteringEngine,
    LocationNotFoundError,
    UnknownCuisineError,
)


def main(argv: list[str] | None = None) -> int:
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
    args = parser.parse_args(argv)

    cuisines = args.cuisines if args.cuisines is not None else ["North Indian"]
    req = RecommendationRequest(
        location=args.location,
        budget=Budget(args.budget) if args.budget else None,
        cuisines=cuisines,
        min_rating=args.min_rating,
        additional_preferences=args.preferences,
        top_k=args.top_k,
    )

    settings = get_settings()
    try:
        repo = RestaurantRepository(settings)
        engine = FilteringEngine(repo, settings)
        started = time.perf_counter()
        selection = engine.select_candidates_detailed(req)
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        response = fallback.rank_candidates(
            selection.candidates,
            req,
            selection.relaxed_constraints,
            resolved_location=selection.resolved_location,
            warnings=selection.warnings,
            latency_ms=elapsed_ms,
        )
    except (RepositoryLoadError, LocationNotFoundError, UnknownCuisineError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(
        f"Location: {response.resolved_location} | Source: {response.meta.source} | "
        f"Candidates considered: {response.meta.candidates_considered} | "
        f"Latency: {response.meta.latency_ms} ms"
    )
    if response.warnings:
        for warning in response.warnings:
            print(f"Warning: {warning}")
    if response.relaxed_constraints:
        print("Relaxed constraints:")
        for note in response.relaxed_constraints:
            print(f"  - {note}")
    if response.summary:
        print(f"\nSummary: {response.summary}")
    if response.message:
        print(f"Note: {response.message}")

    print()
    for item in response.recommendations:
        rating_str = f"{item.rating:.1f}/5 ({item.votes:,} votes)" if item.rating else "Not rated"
        cost_str = (
            f"₹{item.estimated_cost_for_two:,} for two"
            if item.estimated_cost_for_two
            else "Cost N/A"
        )
        print(f"{item.rank}. {item.name} [{item.location}]")
        print(f"   Cuisine: {item.cuisines} | Rating: {rating_str} | Cost: {cost_str}")
        if item.tags:
            print(f"   Tags: {', '.join(item.tags)}")
        print(f"   Why: {item.explanation}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
