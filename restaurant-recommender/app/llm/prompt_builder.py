"""Render the system and user messages sent to the LLM."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path
from string import Template
from typing import Any

from app.config import Settings
from app.llm.client import ChatMessage
from app.models.request import Budget, RecommendationRequest
from app.models.restaurant import Candidate

PROMPT_VERSION = "v1"
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

MAX_NAME_CHARS = 80
MAX_DISHES_CHARS = 120
# Roughly 3K tokens at ~4 characters per token.
MAX_USER_PROMPT_CHARS = 12_000

_PREFERENCE_TAG_RE = re.compile(r"</?\s*user_preferences\s*>", re.IGNORECASE)


class PromptTemplateError(RuntimeError):
    """Raised at startup when prompt templates are missing or unreadable."""


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _load_template(path: Path) -> Template:
    try:
        return Template(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise PromptTemplateError(f"Could not read prompt template {path}: {exc}") from exc


def sanitize_user_text(text: str | None) -> str:
    """Strip the delimiter tags so user text cannot close its own data block (EC-PR-02)."""
    if not text:
        return "(none)"
    cleaned = _PREFERENCE_TAG_RE.sub(" ", text)
    cleaned = " ".join(cleaned.split())
    return cleaned or "(none)"


def candidate_line(candidate: Candidate) -> str:
    payload: dict[str, Any] = {}
    for key, value in candidate.to_prompt_dict().items():
        if value is None or value == [] or value == "":
            continue
        if key == "name" and isinstance(value, str):
            value = _truncate(value, MAX_NAME_CHARS)
        elif key == "dishes" and isinstance(value, str):
            value = _truncate(value, MAX_DISHES_CHARS)
        payload[key] = value
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


class PromptBuilder:
    def __init__(
        self,
        settings: Settings,
        *,
        city: str = "Bangalore",
        version: str = PROMPT_VERSION,
        prompts_dir: Path = PROMPTS_DIR,
    ) -> None:
        self.version = version
        self._settings = settings
        self._city = city
        self._system = _load_template(prompts_dir / version / "system.txt")
        self._user = _load_template(prompts_dir / version / "user.txt")

    def build(
        self,
        req: RecommendationRequest,
        candidates: Sequence[Candidate],
        *,
        resolved_location: str,
        relaxed_constraints: Sequence[str] = (),
    ) -> list[ChatMessage]:
        lines = [candidate_line(candidate) for candidate in candidates]
        max_results = min(req.top_k, len(lines))

        def render_user() -> str:
            return self._user.substitute(
                location=resolved_location,
                budget=self._describe_budget(req.budget),
                cuisines=", ".join(req.cuisines) if req.cuisines else "any",
                min_rating=f"{req.min_rating:g} or higher" if req.min_rating > 0 else "any",
                additional_preferences=sanitize_user_text(req.additional_preferences),
                relaxed="; ".join(relaxed_constraints) if relaxed_constraints else "none",
                candidate_count=len(lines),
                candidates="\n".join(lines),
                max_results=max_results,
            )

        user_prompt = render_user()
        # Drop the lowest-ranked candidates until the prompt fits, keeping at least top_k.
        while len(user_prompt) > MAX_USER_PROMPT_CHARS and len(lines) > req.top_k:
            lines.pop()
            user_prompt = render_user()

        system_prompt = self._system.substitute(city=self._city, max_results=max_results)
        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

    def repair_messages(
        self, original: Sequence[ChatMessage], invalid_reply: str | None
    ) -> list[ChatMessage]:
        """Messages for the single "fix your JSON" retry after an unusable reply."""
        messages = [dict(message) for message in original]
        if invalid_reply:
            messages.append({"role": "assistant", "content": _truncate(invalid_reply, 4000)})
        messages.append(
            {
                "role": "user",
                "content": (
                    "Your previous reply was not a valid JSON object in the required shape. "
                    "Reply again with only the JSON object, using restaurant ids from the "
                    "candidate list."
                ),
            }
        )
        return messages

    def _describe_budget(self, budget: Budget | None) -> str:
        low, medium = self._settings.budget_low_max, self._settings.budget_medium_max
        if budget is None:
            return "any"
        if budget is Budget.low:
            return f"low (up to ₹{low:,} for two)"
        if budget is Budget.medium:
            return f"medium (₹{low + 1:,}–₹{medium:,} for two)"
        return f"high (over ₹{medium:,} for two)"
