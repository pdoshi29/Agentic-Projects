"""In-memory LRU response cache with TTL for recommendation responses."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable

from app.data.ingestion import normalize_key
from app.models.request import RecommendationRequest
from app.models.response import RecommendationResponse
from app.services.filtering import LOCATION_ALIASES

Clock = Callable[[], float]


def normalize_location_for_cache(raw_location: str) -> str:
    """Canonicalize location case, whitespace, and known aliases (EC-CA-02)."""
    key = normalize_key(raw_location)
    alias_target = LOCATION_ALIASES.get(key)
    return normalize_key(alias_target) if alias_target else key


def normalize_preferences_for_cache(preferences: str | None) -> str | None:
    """Collapse whitespace and normalize case for free-text preferences (EC-CA-02, EC-CA-03)."""
    if not preferences:
        return None
    cleaned = " ".join(preferences.split()).lower()
    return cleaned or None


def build_cache_key(
    req: RecommendationRequest,
    *,
    dataset_version: str,
    prompt_version: str,
) -> str:
    """Compute a deterministic SHA-256 key over normalized request + artifact versions."""
    canonical_payload = {
        "dataset_version": dataset_version,
        "prompt_version": prompt_version,
        "location": normalize_location_for_cache(req.location),
        "budget": req.budget.value if req.budget is not None else None,
        "cuisines": sorted(set(req.cuisines)),
        "min_rating": round(float(req.min_rating), 4),
        "additional_preferences": normalize_preferences_for_cache(req.additional_preferences),
        "top_k": req.top_k,
    }
    encoded = json.dumps(canonical_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class ResponseCache:
    """Thread-safe bounded LRU cache with per-entry TTL expiration."""

    def __init__(
        self,
        *,
        max_entries: int = 1024,
        ttl_seconds: float = 3600.0,
        clock: Clock = time.monotonic,
    ) -> None:
        if max_entries <= 0:
            raise ValueError("max_entries must be greater than 0")
        if ttl_seconds < 0:
            raise ValueError("ttl_seconds must be non-negative")

        self._max_entries = max_entries
        self._ttl_seconds = float(ttl_seconds)
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, tuple[float, RecommendationResponse]] = OrderedDict()

    @property
    def max_entries(self) -> int:
        return self._max_entries

    @property
    def ttl_seconds(self) -> float:
        return self._ttl_seconds

    def __len__(self) -> int:
        with self._lock:
            self._purge_expired_unlocked(self._clock())
            return len(self._entries)

    def get(self, key: str) -> RecommendationResponse | None:
        if self._ttl_seconds <= 0:
            return None

        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            expires_at, response = entry
            if now >= expires_at:
                del self._entries[key]
                return None
            self._entries.move_to_end(key)
            return response

    def set(
        self,
        key: str,
        response: RecommendationResponse,
        *,
        ttl_seconds: float | None = None,
    ) -> None:
        effective_ttl = self._ttl_seconds if ttl_seconds is None else float(ttl_seconds)
        if effective_ttl <= 0:
            return

        now = self._clock()
        expires_at = now + effective_ttl
        with self._lock:
            self._purge_expired_unlocked(now)
            self._entries[key] = (expires_at, response)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def _purge_expired_unlocked(self, now: float) -> None:
        expired_keys = [key for key, (expires_at, _) in self._entries.items() if now >= expires_at]
        for key in expired_keys:
            del self._entries[key]
