"""Map free-text user preferences onto the shared restaurant tag vocabulary."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.data.tags import (
    ALL_TAGS,
    BUFFET,
    CAFE,
    DELIVERY,
    DESSERTS,
    FAMILY_FRIENDLY,
    FINE_DINING,
    NIGHTLIFE,
    QUICK_SERVICE,
    TABLE_BOOKING,
)

# Canonical tag -> lowercase keyword / phrase triggers (longest phrases checked first).
TAG_KEYWORDS: dict[str, tuple[str, ...]] = {
    FAMILY_FRIENDLY: (
        "family friendly",
        "family-friendly",
        "kid friendly",
        "kid-friendly",
        "group dinner",
        "with kids",
        "children",
        "family",
        "parents",
        "kids",
    ),
    QUICK_SERVICE: (
        "quick service",
        "quick bites",
        "quick bite",
        "grab and go",
        "on the go",
        "fast service",
        "take away",
        "takeaway",
        "takeout",
        "quick",
        "fast",
    ),
    FINE_DINING: (
        "fine dining",
        "fine-dining",
        "date night",
        "anniversary",
        "upscale",
        "romantic",
        "luxury",
        "fancy",
    ),
    CAFE: (
        "coffee shop",
        "work friendly",
        "café",
        "cafe",
        "coffee",
        "brunch",
        "wifi",
        "cozy",
    ),
    NIGHTLIFE: (
        "drinks and nightlife",
        "microbrewery",
        "craft beer",
        "nightlife",
        "cocktails",
        "brewery",
        "lounge",
        "drinks",
        "party",
        "pub",
        "bar",
    ),
    BUFFET: (
        "all you can eat",
        "unlimited",
        "buffet",
    ),
    DESSERTS: (
        "dessert parlor",
        "sweet tooth",
        "ice cream",
        "desserts",
        "dessert",
        "pastry",
        "bakery",
        "sweets",
        "cake",
    ),
    DELIVERY: (
        "home delivery",
        "online order",
        "order online",
        "delivery",
        "deliver",
    ),
    TABLE_BOOKING: (
        "table booking",
        "book a table",
        "book table",
        "reservation",
        "reservations",
        "reserve",
    ),
}

TAG_LABELS: dict[str, str] = {
    QUICK_SERVICE: "quick service",
    FAMILY_FRIENDLY: "family-friendly",
    FINE_DINING: "fine dining",
    CAFE: "cafe",
    NIGHTLIFE: "nightlife",
    BUFFET: "buffet",
    DESSERTS: "desserts",
    DELIVERY: "delivery",
    TABLE_BOOKING: "table booking",
}

_CLAUSE_SPLIT_RE = re.compile(r"[,.;!?\n]+|\b(?:but|however|although|though)\b", re.IGNORECASE)
_WORD_RE = re.compile(r"[a-z0-9']+")
_NEGATIONS = frozenset(
    {"no", "not", "without", "avoid", "avoiding", "never", "dont", "don't", "skip", "non"}
)
_NEGATION_WINDOW = 3


@dataclass(frozen=True)
class PreferenceSignals:
    preferred_tags: tuple[str, ...]
    negated_tags: tuple[str, ...]


def _compile_patterns() -> dict[str, list[tuple[re.Pattern[str], tuple[str, ...]]]]:
    compiled: dict[str, list[tuple[re.Pattern[str], tuple[str, ...]]]] = {}
    for tag, phrases in TAG_KEYWORDS.items():
        ordered = sorted(phrases, key=len, reverse=True)
        entries: list[tuple[re.Pattern[str], tuple[str, ...]]] = []
        for phrase in ordered:
            normalized = phrase.replace("-", " ").lower()
            tokens = tuple(_WORD_RE.findall(normalized))
            pattern = re.compile(r"\b" + r"[\s\-]+".join(re.escape(t) for t in tokens) + r"\b")
            entries.append((pattern, tokens))
        compiled[tag] = entries
    return compiled


_COMPILED_PATTERNS = _compile_patterns()


def _is_negated(clause_words: list[str], match_start_word_idx: int) -> bool:
    window_start = max(0, match_start_word_idx - _NEGATION_WINDOW)
    preceding = clause_words[window_start:match_start_word_idx]
    return any(word in _NEGATIONS for word in preceding)


def extract_preferences(text: str | None) -> PreferenceSignals:
    """Extract positive and negated tags from free-text preferences."""
    if not text or not text.strip():
        return PreferenceSignals(preferred_tags=(), negated_tags=())

    # Fold café -> cafe so word boundaries work consistently on ASCII tokens.
    folded = text.lower().replace("café", "cafe")
    positive: set[str] = set()
    negated: set[str] = set()

    for raw_clause in _CLAUSE_SPLIT_RE.split(folded):
        clause = raw_clause.strip()
        if not clause:
            continue
        word_spans = [(m.group(0), m.start()) for m in _WORD_RE.finditer(clause)]
        if not word_spans:
            continue
        words = [w for w, _ in word_spans]
        starts = [pos for _, pos in word_spans]

        for tag, patterns in _COMPILED_PATTERNS.items():
            for pattern, _ in patterns:
                for match in pattern.finditer(clause):
                    # Locate word index corresponding to match.start().
                    word_idx = sum(1 for pos in starts if pos < match.start())
                    if _is_negated(words, word_idx):
                        negated.add(tag)
                    else:
                        positive.add(tag)

    # If a tag is negated anywhere (e.g. "no buffet"), never boost it (EC-PREF-03).
    positive -= negated
    ordered_pos = tuple(tag for tag in ALL_TAGS if tag in positive)
    ordered_neg = tuple(tag for tag in ALL_TAGS if tag in negated)
    return PreferenceSignals(preferred_tags=ordered_pos, negated_tags=ordered_neg)


def extract_preference_tags(text: str | None) -> list[str]:
    """Return canonical positive tags inferred from ``text``."""
    return list(extract_preferences(text).preferred_tags)
