"""PlatePick: Streamlit UI for the restaurant recommendation API.

Run with the API already started:
    streamlit run frontend/streamlit_app.py

``API_BASE_URL`` (default ``http://localhost:8000``) points the UI at the backend.
"""

from __future__ import annotations

import dataclasses
import html
import os
import re
import zlib
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import httpx
import streamlit as st
import streamlit.components.v1 as components

BRAND = "PlatePick"
DEFAULT_API_BASE_URL = "http://localhost:8000"
# Must exceed the backend's LLM_TOTAL_TIMEOUT_SECONDS so the API can finish its fallback.
REQUEST_TIMEOUT_SECONDS = 45.0
METADATA_CACHE_SECONDS = 600
MAX_PREFERENCES_CHARS = 300
DEFAULT_LOCATION = "Indiranagar"
ANY_BUDGET = "any"
BUDGET_OPTIONS = [ANY_BUDGET, "low", "medium", "high"]
TRENDING_COUNT = 5

FORM_DEFAULTS: dict[str, Any] = {
    "budget": ANY_BUDGET,
    "cuisines": [],
    "min_rating": 0.0,
    "preferences": "",
    "top_k": 5,
}

_MARKDOWN_SPECIAL_RE = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~$:])")


def api_base_url() -> str:
    """Resolve the API URL from the environment, then Streamlit secrets, then the local default."""
    value = os.environ.get("API_BASE_URL", "").strip()
    if not value:
        try:
            value = str(st.secrets.get("API_BASE_URL", "")).strip()
        except Exception:  # no secrets.toml locally raises; treat it as unset
            value = ""
    return (value or DEFAULT_API_BASE_URL).rstrip("/")


# --------------------------------------------------------------------------- API client


@dataclasses.dataclass
class ApiError(Exception):
    """A failed API call, carrying enough detail to show a field-specific message."""

    kind: str
    message: str
    status_code: int | None = None
    field: str | None = None
    suggestions: list[str] = dataclasses.field(default_factory=list)
    request_id: str | None = None

    def __str__(self) -> str:
        return self.message


def _validation_messages(detail: object) -> list[str]:
    if not isinstance(detail, list):
        return [str(detail)] if detail else []
    messages: list[str] = []
    for error in detail:
        if not isinstance(error, dict):
            continue
        loc = [str(part) for part in error.get("loc", []) if part != "body"]
        name = ".".join(loc) or "request"
        messages.append(f"{name}: {error.get('msg', 'invalid value')}")
    return messages


def error_from_response(response: httpx.Response) -> ApiError:
    request_id = response.headers.get("X-Request-ID")
    try:
        body: Any = response.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}

    status = response.status_code
    code = body.get("error_code")
    suggestions = [str(s) for s in body.get("suggestions") or []]
    detail = body.get("detail")

    if status == 404 and code == "location_not_found":
        return ApiError(
            "location_not_found",
            str(detail),
            status,
            field="location",
            suggestions=suggestions,
            request_id=request_id,
        )
    if status == 422 and code == "unknown_cuisine":
        return ApiError(
            "unknown_cuisine",
            str(detail),
            status,
            field="cuisines",
            suggestions=suggestions,
            request_id=request_id,
        )
    if status == 422:
        messages = _validation_messages(detail)
        return ApiError(
            "validation",
            "; ".join(messages) or "Some inputs are invalid.",
            status,
            request_id=request_id,
        )
    if status == 503:
        return ApiError(
            "unavailable",
            str(detail or "The recommendation service is temporarily unavailable."),
            status,
            request_id=request_id,
        )
    return ApiError(
        "server",
        f"Something went wrong on our side (HTTP {status}). Please try again.",
        status,
        request_id=request_id,
    )


class ApiClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._transport = transport

    def get_metadata(self) -> dict[str, Any]:
        return self._request("GET", "/api/v1/metadata")

    def get_recommendations(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/api/v1/recommendations", json=payload)

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            with httpx.Client(
                base_url=self._base_url, timeout=self._timeout, transport=self._transport
            ) as client:
                response = client.request(method, path, **kwargs)
        except httpx.TimeoutException:
            raise ApiError(
                "timeout", "We took too long to find your picks. Please try again."
            ) from None
        except httpx.HTTPError:
            raise ApiError(
                "connection",
                f"Could not reach the recommendation API at {self._base_url}. "
                "Make sure it is running.",
            ) from None

        if response.status_code != 200:
            raise error_from_response(response)
        try:
            body = response.json()
        except ValueError:
            raise ApiError("server", "The API returned an invalid response.") from None
        if not isinstance(body, dict):
            raise ApiError("server", "The API returned an invalid response.")
        return body


# --------------------------------------------------------------------------- formatting


def build_payload(
    *,
    location: str,
    budget: str,
    cuisines: list[str],
    min_rating: float,
    preferences: str,
    top_k: int,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "location": location,
        "cuisines": cuisines,
        "min_rating": float(min_rating),
        "top_k": int(top_k),
    }
    if budget != ANY_BUDGET:
        payload["budget"] = budget
    cleaned = preferences.strip()[:MAX_PREFERENCES_CHARS]
    if cleaned:
        payload["additional_preferences"] = cleaned
    return payload


def escape_markdown(text: str) -> str:
    """Render API text literally, so LLM or catalogue text cannot inject links or formatting."""
    return _MARKDOWN_SPECIAL_RE.sub(r"\\\1", text)


def format_rating(rating: float | None, votes: int | None = None) -> str:
    if rating is None:
        return "Not rated"
    text = f"{rating:.1f}/5"
    if votes:
        text += f" ({votes:,} votes)"
    return text


def format_cost(cost: int | None) -> str:
    if not cost or cost <= 0:
        return "Cost not available"
    return f"₹{cost:,} for two"


def budget_label(tier: str, budget_tiers: dict[str, Any]) -> str:
    if tier == ANY_BUDGET:
        return "Any budget"
    bounds = budget_tiers.get(tier) or {}
    low, high = bounds.get("min"), bounds.get("max")
    if low is None and high is not None:
        return f"{tier.title()} (up to ₹{high:,})"
    if high is None and low is not None:
        return f"{tier.title()} (₹{low:,}+)"
    if low is not None and high is not None:
        return f"{tier.title()} (₹{low:,}–₹{high:,})"
    return tier.title()


def cuisine_label(cuisine: str) -> str:
    return cuisine.title()


def safe_url(url: object) -> str | None:
    text = str(url or "").strip()
    if text.lower().startswith(("https://", "http://")):
        return text
    return None


def directions_url(item: dict[str, Any], city: str = "Bangalore") -> str:
    parts = [str(item.get("name") or ""), str(item.get("location") or ""), city]
    query = ", ".join(part for part in parts if part)
    return f"https://www.google.com/maps/search/?api=1&query={quote_plus(query)}"


# --------------------------------------------------------------------------- food photos

_PHOTO_BASE = "https://images.unsplash.com/photo-"
HERO_PHOTO = "1414235077428-338989a2e8c0"
RESULTS_PHOTO = "1517248135467-4c7edcad34c4"

_PHOTO_POOLS: dict[str, tuple[str, ...]] = {
    "biryani": (
        "1631515243349-e0cb75fb8d3a",
        "1563379091339-03b21ab4a4f8",
        "1603133872878-684f208fb84b",
    ),
    "north_indian": (
        "1585937421612-70a008356fbe",
        "1617692855027-33b14f061079",
        "1588166524941-3bf61a9c41db",
        "1606491956689-2ea866880c84",
    ),
    "south_indian": (
        "1589301760014-d929f3979dbc",
        "1630383249896-424e482df921",
        "1626777552726-4a6b54c97e46",
    ),
    "chinese": (
        "1525755662778-989d0524087e",
        "1512058564366-18510be2db19",
        "1563245372-f21724e3856d",
    ),
    "momos": (
        "1496116218417-1a781b1c416c",
        "1534422298391-e4f8c172dddb",
        "1563245372-f21724e3856d",
    ),
    "asian": (
        "1559847844-5315695dadae",
        "1504674900247-0877df9cc836",
        "1579584425555-c3ce17fd4351",
    ),
    "japanese": ("1579584425555-c3ce17fd4351", "1559847844-5315695dadae"),
    "pizza": (
        "1513104890138-7c749659a591",
        "1565299624946-b28f40a0ae38",
        "1574071318508-1cdbab80d002",
    ),
    "burger": ("1568901346375-23c9450c58cd", "1550547660-d9450f859349"),
    "dessert": (
        "1488477181946-6428a0291777",
        "1551024601-bec78aea704b",
        "1567620905732-2d1ec7ab7445",
    ),
    "cafe": (
        "1495474472287-4d71bcdd2085",
        "1509042239860-f550ce710b93",
        "1567620905732-2d1ec7ab7445",
    ),
    "healthy": ("1546069901-ba9599a7e63c", "1540189549336-e6e99c3679fe"),
    "street": (
        "1601050690597-df0568f70950",
        "1610192244261-3f33de3f55e4",
        "1606491956689-2ea866880c84",
    ),
    "default": (
        "1476224203421-9ac39bcb3327",
        "1504674900247-0877df9cc836",
        "1482049016688-2d3e1b311543",
        "1540189549336-e6e99c3679fe",
    ),
}

# Ordered (keyword, pool) pairs; keywords match at a word start, so "tea" never matches "steak".
_PHOTO_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("biryani", "biryani"),
    ("hyderabadi", "biryani"),
    ("pizza", "pizza"),
    ("italian", "pizza"),
    ("burger", "burger"),
    ("fast food", "burger"),
    ("american", "burger"),
    ("momos", "momos"),
    ("tibetan", "momos"),
    ("chinese", "chinese"),
    ("japanese", "japanese"),
    ("sushi", "japanese"),
    ("thai", "asian"),
    ("asian", "asian"),
    ("korean", "asian"),
    ("seafood", "asian"),
    ("south indian", "south_indian"),
    ("kerala", "south_indian"),
    ("andhra", "south_indian"),
    ("chettinad", "south_indian"),
    ("mangalorean", "south_indian"),
    ("north indian", "north_indian"),
    ("mughlai", "north_indian"),
    ("kebab", "north_indian"),
    ("bbq", "north_indian"),
    ("street food", "street"),
    ("chaat", "street"),
    ("rolls", "street"),
    ("dessert", "dessert"),
    ("bakery", "dessert"),
    ("ice cream", "dessert"),
    ("mithai", "dessert"),
    ("cafe", "cafe"),
    ("coffee", "cafe"),
    ("beverages", "cafe"),
    ("tea", "cafe"),
    ("juices", "healthy"),
    ("salad", "healthy"),
    ("healthy", "healthy"),
)


def photo_url(photo_id: str, width: int = 800) -> str:
    return f"{_PHOTO_BASE}{photo_id}?auto=format&fit=crop&w={width}&q=70"


def photo_pools(cuisines: str | None, rest_type: str | None = None) -> list[tuple[str, ...]]:
    """Photo pools in preference order: cuisines as listed, then restaurant type, then generic."""
    parts = [p.strip().lower() for p in (cuisines or "").split(",") if p.strip()]
    if rest_type:
        parts.append(rest_type.lower())
    names: list[str] = []
    for part in parts:
        for keyword, pool in _PHOTO_KEYWORDS:
            if re.search(rf"\b{re.escape(keyword)}", part):
                if pool not in names:
                    names.append(pool)
                break
    names.append("default")
    return [_PHOTO_POOLS[name] for name in dict.fromkeys(names)]


def photo_pool(cuisines: str | None, rest_type: str | None = None) -> tuple[str, ...]:
    return photo_pools(cuisines, rest_type)[0]


def food_photo_id(item: dict[str, Any], avoid: Iterable[str] = ()) -> str:
    """Return a stable photo for a restaurant, avoiding repeats while any matching photo is left."""
    pools = photo_pools(item.get("cuisines"), item.get("rest_type"))
    seed = str(item.get("restaurant_id") or item.get("name") or "")
    start = zlib.crc32(seed.encode("utf-8"))
    taken = set(avoid)
    for pool in pools:
        for offset in range(len(pool)):
            candidate = pool[(start + offset) % len(pool)]
            if candidate not in taken:
                return candidate
    return pools[0][start % len(pools[0])]


# --------------------------------------------------------------------------- markup

_STYLES_PATH = Path(__file__).with_name("styles.css")
# Public Sans under the SIL Open Font License; keep OFL.txt beside font.css.
_FONT_PATH = Path(__file__).with_name("font.css")
_CUISINE_SHELF_DIR = Path(__file__).with_name("cuisine_shelf")
CUISINE_SHELF_HEIGHT = 640
_cuisine_shelf_component = components.declare_component(
    "cuisine_shelf", path=str(_CUISINE_SHELF_DIR)
)


def _html(*parts: str) -> str:
    # Keep the markup on one line: indentation or blank lines would make Markdown treat it as code.
    return "".join(parts)


def _img(photo_id: str, alt: str, width: int = 800, *, eager: bool = False) -> str:
    loading = 'fetchpriority="high"' if eager else 'loading="lazy"'
    return (
        f'<img src="{html.escape(photo_url(photo_id, width))}" alt="{html.escape(alt)}" '
        f'{loading} referrerpolicy="no-referrer">'
    )


def navbar_html(city: str, *, show_links: bool) -> str:
    links = (
        '<div class="pp-nav-links"><a href="#search" target="_self">Find a table</a>'
        '<a href="#cuisines" target="_self">Cuisines</a>'
        '<a href="#trending" target="_self">Trending</a>'
        '<a href="#about" target="_self">About</a></div>'
        if show_links
        else ""
    )
    return _html(
        '<nav class="pp-nav" aria-label="Main">',
        '<span class="pp-brand-name">PlatePick</span>',
        links,
        f'<span class="pp-city">{html.escape(city)}</span>',
        "</nav>",
    )


def _hero_media(photo_id: str, alt: str) -> str:
    return f'<div class="pp-hero-media">{_img(photo_id, alt, 1800, eager=True)}</div>'


def home_hero_html(city: str, restaurant_count: int = 0) -> str:
    place = html.escape(city)
    scope = (
        f"We search {restaurant_count // 100 * 100:,}+ listings"
        if restaurant_count >= 1000
        else "We search every listing"
    )
    return _html(
        '<section class="pp-hero">',
        _hero_media(HERO_PHOTO, "A plated dish being served at a candlelit restaurant table"),
        f'<h1 class="pp-title">{place} restaurants, shortlisted for you</h1>',
        '<p class="pp-hero-sub">Pick a neighbourhood, a budget and a cuisine. ',
        f"{scope} and tell you why each place fits.</p>",
        '<div class="pp-hero-action"><a class="ts-button" href="#search" target="_self">',
        "<span>Start your search</span></a></div>",
        "</section>",
        '<div id="search" class="pp-anchor"></div>',
    )


def trending_card_html(item: dict[str, Any], photo_id: str) -> str:
    rank = int(item.get("rank") or 1)
    name = str(item.get("name") or "Restaurant")
    cuisines = ", ".join(
        c.strip() for c in str(item.get("cuisines") or "").split(",")[:2] if c.strip()
    )
    location = str(item.get("location") or "")
    meta = " · ".join(part for part in (cuisines, location) if part)
    rating = item.get("rating")
    votes = int(item.get("votes") or 0)
    facts = []
    if isinstance(rating, int | float):
        votes_text = f" from {votes:,} ratings" if votes else ""
        facts.append(f'<span class="pp-star" aria-hidden="true">★</span> {rating:.1f}{votes_text}')
    facts.append(html.escape(format_cost(item.get("estimated_cost_for_two"))))
    dishes = [d.strip() for d in str(item.get("dish_liked") or "").split(",") if d.strip()][:2]
    dish_line = (
        f'<div class="pp-tdish">Try the {html.escape(" and ".join(dishes))}</div>'
        if dishes
        else ""
    )
    media_width = 1000 if rank == 1 else 600
    link = (
        f'<a class="pp-tlink" href="{html.escape(directions_url(item))}" target="_blank" '
        f'rel="noopener noreferrer" aria-label="{html.escape(name)}, ranked {rank}, '
        f'open in Google Maps">{html.escape(name)}</a>'
    )
    return _html(
        '<li class="pp-tcard">',
        f'<div class="pp-tmedia">{_img(photo_id, f"Food at {name}", media_width)}',
        f'<span class="pp-trank" aria-hidden="true">#{rank}</span></div>',
        '<div class="pp-tbody">',
        f'<div class="pp-tname">{link}</div>',
        f'<div class="pp-tmeta">{html.escape(meta)}</div>',
        f'<div class="pp-tfacts">{" · ".join(facts)}</div>',
        dish_line,
        "</div></li>",
    )


def trending_html(featured: list[dict[str, Any]], city: str) -> str:
    used: list[str] = []
    cards: list[str] = []
    for item in featured[:TRENDING_COUNT]:
        photo_id = food_photo_id(item, avoid=used)
        used.append(photo_id)
        cards.append(trending_card_html(item, photo_id))
    return _html(
        '<div id="trending" class="pp-anchor"></div>',
        '<div class="pp-sec-head">',
        f'<h2 class="pp-sec-title">Trending in {html.escape(city)}</h2>',
        '<p class="pp-sec-sub">Ranked by popularity and rating, one per cuisine. '
        "Open a place to see it on Google Maps.</p></div>",
        f'<ol class="pp-tgrid">{"".join(cards)}</ol>',
    )


def about_html(metadata: dict[str, Any]) -> str:
    city = html.escape(str(metadata.get("city", "Bangalore")))
    rows = int(metadata.get("row_count") or 0)
    rounded = rows // 100 * 100 if rows >= 1000 else rows
    locs = len(metadata.get("locations") or [])
    cuisines = len(metadata.get("cuisines") or [])
    features = (
        (
            "Picks that fit you",
            "Every suggestion matches your neighbourhood, budget, cuisine and rating. "
            "We never quietly bend your filters.",
        ),
        (
            "Know why, not just what",
            "Each pick comes with a short note on why it suits you: "
            "the dishes people love, the price, the vibe.",
        ),
        (
            "Every neighbourhood",
            f"From Indiranagar cafés to Koramangala biryani joints, we cover {locs} "
            f"localities across {city}.",
        ),
    )
    points = "".join(
        f'<div class="pp-feature"><dt class="pp-feature-title">{title}</dt>'
        f'<dd class="pp-feature-text">{text}</dd></div>'
        for title, text in features
    )
    stats = (
        (f"{rounded:,}+", "Restaurants listed"),
        (str(locs), "Neighbourhoods"),
        (str(cuisines), "Cuisines"),
    )
    stat_markup = "".join(
        f'<div class="pp-stat"><div class="pp-stat-num">{html.escape(num)}</div>'
        f'<div class="pp-stat-lbl">{label}</div></div>'
        for num, label in stats
    )
    return _html(
        '<div id="about" class="pp-anchor"></div>',
        '<section class="pp-about"><div class="pp-about-intro">',
        '<h2 class="pp-sec-title">About PlatePick</h2>',
        '<p class="pp-about-text">PlatePick is a restaurant guide for ',
        f"{city}. Instead of endless lists, you say what you feel like and ",
        "get a short list of places, each with a reason attached.</p>",
        f'<div class="pp-stats">{stat_markup}</div></div>',
        f'<dl class="pp-features">{points}</dl></section>',
    )


def footer_html() -> str:
    return _html(
        '<footer class="pp-footer">',
        '<span class="pp-brand-name pp-brand-sm">PlatePick</span>',
        '<div class="pp-footer-text">© 2026 PlatePick, Bangalore. ',
        "Menus, prices and timings can change, so check with the restaurant before you go.</div>",
        "</footer>",
    )


def results_hero_html(location: str, count: int, chips: list[str]) -> str:
    place = html.escape(location)
    title = f"Top pick in {place}" if count == 1 else f"Top {count} picks in {place}"
    chip_markup = "".join(f'<span class="pp-hchip">{html.escape(c)}</span>' for c in chips)
    return _html(
        '<section class="pp-rhero">',
        _hero_media(RESULTS_PHOTO, "A restaurant dining room with set tables"),
        f'<h1 class="pp-title pp-title-sm">{title}</h1>',
        f'<div class="pp-hchips">{chip_markup}</div>' if chip_markup else "",
        "</section>",
    )


def summary_html(summary: str, label: str) -> str:
    return _html(
        '<div class="pp-summary">',
        f'<div class="pp-summary-label">{html.escape(label)}</div>',
        f'<div class="pp-summary-text">{html.escape(summary)}</div>',
        "</div>",
    )


def card_html(item: dict[str, Any], photo_id: str | None = None) -> str:
    rank = int(item.get("rank") or 0)
    top = rank == 1
    cuisines = str(item.get("cuisines") or "")
    rating = item.get("rating")
    name = str(item.get("name") or "Unnamed restaurant")
    photo = photo_id or food_photo_id(item)

    place = " · ".join(
        html.escape(str(part)) for part in (item.get("location"), item.get("address")) if part
    )
    chips = [
        f'<span class="pp-chip">{html.escape(c.strip())}</span>'
        for c in cuisines.split(",")[:4]
        if c.strip()
    ] or ['<span class="pp-chip">Cuisine not listed</span>']
    if item.get("online_order"):
        chips.append('<span class="pp-chip pp-ok">✓ Online order</span>')
    if item.get("book_table"):
        chips.append('<span class="pp-chip pp-ok">✓ Table booking</span>')

    rating_class = "pp-rating" if rating is not None else "pp-rating pp-unrated"
    rating_text = html.escape(format_rating(rating, item.get("votes")))
    star = '<span class="pp-star" aria-hidden="true">★</span>' if rating is not None else ""
    cost_text = html.escape(format_cost(item.get("estimated_cost_for_two")))
    link = (
        f'<a class="pp-link" href="{html.escape(directions_url(item))}" target="_blank" '
        f'rel="noopener noreferrer" aria-label="Directions to {html.escape(name)}">'
        "Get directions</a>"
    )
    loc_parts = (['<span class="pp-top-label">Top pick</span>'] if top else []) + (
        [place] if place else []
    )
    dishes = str(item.get("dish_liked") or "").strip()
    dish_markup = (
        f'<div class="pp-dishes"><span>Popular dishes:</span> {html.escape(dishes)}</div>'
        if dishes
        else ""
    )

    return _html(
        f'<div class="pp-card{" pp-top" if top else ""}">',
        f'<div class="pp-visual">{_img(photo, f"Food at {name}", 700)}</div>',
        '<div class="pp-body">',
        '<div class="pp-head"><div style="min-width:0">',
        f'<div class="pp-loc">{" · ".join(loc_parts)}</div>' if loc_parts else "",
        f'<h3 class="pp-name">{html.escape(name)}</h3>',
        f'<div class="pp-sub">{html.escape(str(item["rest_type"]))}</div>'
        if item.get("rest_type")
        else "",
        f'</div><span class="{rating_class}">{star}{rating_text}</span></div>',
        f'<div class="pp-chips">{"".join(chips)}</div>',
        '<div class="pp-why"><div class="pp-why-label">Why it fits</div>',
        f'<div class="pp-why-text">{html.escape(str(item.get("explanation") or ""))}</div></div>',
        dish_markup,
        '<div class="pp-foot">',
        f'<span class="pp-cost">{cost_text}</span>',
        link,
        "</div></div></div>",
    )


def loading_html() -> str:
    return _html(
        '<div class="pp-loading">Finding your perfect table…</div>',
        '<div class="pp-skeleton"></div>' * 3,
    )


def search_chips(payload: dict[str, Any] | None, budget_tiers: dict[str, Any]) -> list[str]:
    if not payload:
        return []
    chips = [budget_label(str(payload.get("budget") or ANY_BUDGET), budget_tiers)]
    cuisines = [cuisine_label(c) for c in payload.get("cuisines") or []]
    chips.append(", ".join(cuisines) if cuisines else "Any cuisine")
    if payload.get("min_rating"):
        chips.append(f"★ {float(payload['min_rating']):.1f}+")
    if payload.get("additional_preferences"):
        chips.append(f"“{payload['additional_preferences']}”")
    return chips


# --------------------------------------------------------------------------- UI


def _markup(markup: str, container: Any = st) -> None:
    container.markdown(markup, unsafe_allow_html=True)


@st.cache_data(ttl=METADATA_CACHE_SECONDS, show_spinner="Getting things ready...")
def load_metadata(base_url: str) -> dict[str, Any]:
    return ApiClient(base_url, timeout=10.0).get_metadata()


def _init_state() -> None:
    defaults: dict[str, Any] = {
        "view": "home",
        "pending_payload": None,
        "last_payload": None,
        "last_shelf_nonce": None,
        "response": None,
        "error": None,
        **FORM_DEFAULTS,
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)
    # The form moves between the home page and the results expander; re-assigning the keys
    # keeps Streamlit from discarding their values when the widgets change container.
    for key in (*FORM_DEFAULTS, "location"):
        if key in st.session_state:
            st.session_state[key] = st.session_state[key]


def _payload_from_state() -> dict[str, Any]:
    state = st.session_state
    return build_payload(
        location=str(state["location"]),
        budget=str(state["budget"]),
        cuisines=list(state["cuisines"]),
        min_rating=float(state["min_rating"]),
        preferences=str(state["preferences"] or ""),
        top_k=int(state["top_k"]),
    )


def _queue_search(payload: dict[str, Any]) -> None:
    st.session_state["pending_payload"] = payload
    st.session_state["view"] = "results"
    st.session_state["error"] = None


def _use_location(suggestion: str) -> None:
    st.session_state["location"] = suggestion
    _queue_search(_payload_from_state())


def _use_cuisine(suggestion: str) -> None:
    st.session_state["cuisines"] = [suggestion]
    _queue_search(_payload_from_state())


def _go_home() -> None:
    st.session_state["view"] = "home"
    st.session_state["response"] = None
    st.session_state["error"] = None


def _apply_preset(
    location: str,
    budget: str,
    cuisines: list[str],
    min_rating: float,
    preferences: str,
) -> None:
    st.session_state["location"] = location
    st.session_state["budget"] = budget
    st.session_state["cuisines"] = cuisines
    st.session_state["min_rating"] = min_rating
    st.session_state["preferences"] = preferences
    _queue_search(_payload_from_state())


def _quick_presets(metadata: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    locations: list[str] = metadata.get("locations") or []
    cuisines_set = set(metadata.get("cuisines") or [])
    if not locations:
        return []

    def pick_loc(preferred: str) -> str:
        return preferred if preferred in locations else locations[0]

    def pick_cuisines(*names: str) -> list[str]:
        return [c for c in names if c in cuisines_set]

    ind = pick_loc("Indiranagar")
    kor = pick_loc("Koramangala 5th Block")
    return [
        (
            f"Biryani in {ind}",
            {
                "location": ind,
                "budget": ANY_BUDGET,
                "cuisines": pick_cuisines("biryani", "north indian")[:1],
                "min_rating": 4.0,
                "preferences": "popular dinner spot",
            },
        ),
        (
            f"Cosy cafés in {kor.removesuffix(' 5th Block')}",
            {
                "location": kor,
                "budget": "medium",
                "cuisines": pick_cuisines("cafe"),
                "min_rating": 4.0,
                "preferences": "cozy vibe, good coffee",
            },
        ),
        (
            f"Under ₹500 in {pick_loc('BTM')}",
            {
                "location": pick_loc("BTM"),
                "budget": "low",
                "cuisines": [],
                "min_rating": 3.5,
                "preferences": "quick service, great value",
            },
        ),
        (
            f"Date night in {ind}",
            {
                "location": ind,
                "budget": "high",
                "cuisines": [],
                "min_rating": 4.0,
                "preferences": "weekend dinner, table booking",
            },
        ),
    ]


def render_form(metadata: dict[str, Any], busy: bool) -> dict[str, Any] | None:
    locations: list[str] = metadata.get("locations", [])
    cuisines: list[str] = metadata.get("cuisines", [])
    budget_tiers: dict[str, Any] = metadata.get("budget_tiers", {})

    if "location" not in st.session_state and locations:
        st.session_state["location"] = (
            DEFAULT_LOCATION if DEFAULT_LOCATION in locations else locations[0]
        )

    with st.form("search", border=False):
        top = st.columns([1.1, 1, 1.5])
        location = top[0].selectbox(
            "Neighbourhood",
            locations,
            key="location",
            help=f"Localities across {metadata.get('city', 'the city')}. Type to search.",
            disabled=busy,
        )
        budget = top[1].selectbox(
            "Budget for two",
            BUDGET_OPTIONS,
            format_func=lambda tier: budget_label(tier, budget_tiers),
            key="budget",
            disabled=busy,
        )
        selected_cuisines = top[2].multiselect(
            "Cuisines",
            cuisines,
            format_func=cuisine_label,
            key="cuisines",
            placeholder="Any cuisine",
            max_selections=10,
            disabled=busy,
        )
        bottom = st.columns([1.1, 1, 1.5])
        min_rating = bottom[0].slider(
            "Minimum rating", 0.0, 5.0, step=0.5, format="%.1f", key="min_rating", disabled=busy
        )
        top_k = bottom[1].number_input(
            "Number of results", min_value=1, max_value=10, step=1, key="top_k", disabled=busy
        )
        preferences = bottom[2].text_input(
            "Anything else?",
            key="preferences",
            max_chars=MAX_PREFERENCES_CHARS,
            placeholder="e.g. family-friendly, rooftop, quick service",
            disabled=busy,
        )
        submitted = st.form_submit_button(
            "Finding your table…" if busy else "Find restaurants",
            key="search_submit",
            icon=":material/search:",
            type="primary",
            width="stretch",
            disabled=busy,
        )

    if not submitted or location is None:
        return None
    return build_payload(
        location=location,
        budget=str(budget),
        cuisines=list(selected_cuisines),
        min_rating=float(min_rating),
        preferences=preferences or "",
        top_k=int(top_k),
    )


def render_error(error: ApiError) -> None:
    if error.kind == "location_not_found":
        st.error(f"**We don't cover that area yet.** {escape_markdown(error.message)}")
        if error.suggestions:
            st.write("Try one of these neighbourhoods:")
            cols = st.columns(min(len(error.suggestions), 5))
            for col, suggestion in zip(cols, error.suggestions[:5], strict=False):
                col.button(
                    suggestion, key=f"loc_{suggestion}", on_click=_use_location, args=(suggestion,)
                )
    elif error.kind == "unknown_cuisine":
        st.error(f"**Unknown cuisine.** {escape_markdown(error.message)}")
        if error.suggestions:
            st.write("Similar cuisines:")
            cols = st.columns(min(len(error.suggestions), 5))
            for col, suggestion in zip(cols, error.suggestions[:5], strict=False):
                col.button(
                    cuisine_label(suggestion),
                    key=f"cuisine_{suggestion}",
                    on_click=_use_cuisine,
                    args=(suggestion,),
                )
    elif error.kind == "validation":
        st.error(f"**Please check your inputs.** {escape_markdown(error.message)}")
    else:
        st.error(escape_markdown(error.message))

    if error.request_id:
        st.caption(f"Reference: {error.request_id}")


def render_results(response: dict[str, Any], metadata: dict[str, Any]) -> None:
    meta = response.get("meta") or {}
    recommendations: list[dict[str, Any]] = response.get("recommendations") or []
    payload = st.session_state.get("last_payload") or {}

    if recommendations:
        location = response.get("resolved_location") or payload.get("location") or "Bangalore"
        chips = search_chips(payload, metadata.get("budget_tiers") or {})
        _markup(results_hero_html(str(location), len(recommendations), chips))

        if response.get("summary"):
            _markup(summary_html(str(response["summary"]), "Why these picks"))

    for warning in response.get("warnings") or []:
        st.info(escape_markdown(str(warning)), icon=":material/info:")

    if meta.get("source") == "fallback" and recommendations:
        st.info(
            "Personalised notes are temporarily unavailable. Showing the top matches ranked by "
            "rating and popularity instead.",
            icon=":material/info:",
        )

    if not recommendations:
        message = response.get("message") or "No restaurants matched all of your filters."
        st.warning(
            f"**{escape_markdown(str(message))}**\n\n"
            "We kept every filter exactly as you set it. Try a wider budget, a lower minimum "
            "rating, fewer cuisines, or a nearby neighbourhood.",
            icon=":material/search_off:",
        )
        return

    if response.get("message"):
        st.info(
            f"{escape_markdown(str(response['message']))} "
            "All your selected filters were kept strict.",
            icon=":material/filter_alt:",
        )

    used: list[str] = []
    for item in recommendations:
        photo_id = food_photo_id(item, avoid=used)
        used.append(photo_id)
        _markup(card_html(item, photo_id))

    considered = int(meta.get("candidates_considered") or 0)
    if considered:
        st.caption(f"Picked from {considered:,} restaurants that matched your filters.")


def cuisine_shelf_head_html(city: str) -> str:
    return _html(
        '<div id="cuisines" class="pp-anchor"></div>',
        '<div class="pp-sec-head">',
        '<h2 class="pp-sec-title">Seven cuisine guides, curated for your table</h2>',
        f'<p class="pp-sec-sub">Turn the shelf, open a guide, and press Find spots to search '
        f"{html.escape(city)} for that cuisine.</p>",
        "</div>",
    )


def _consume_shelf_selection(metadata: dict[str, Any]) -> None:
    raw = st.session_state.get("pp_cuisine_shelf")
    if not isinstance(raw, dict):
        return
    nonce = raw.get("nonce")
    if nonce is None or nonce == st.session_state.get("last_shelf_nonce"):
        return
    st.session_state["last_shelf_nonce"] = nonce

    locations: list[str] = metadata.get("locations") or []
    if "location" not in st.session_state and locations:
        st.session_state["location"] = (
            DEFAULT_LOCATION if DEFAULT_LOCATION in locations else locations[0]
        )
    if "location" not in st.session_state:
        return

    available = set(metadata.get("cuisines") or [])
    requested = [str(c).strip().lower() for c in (raw.get("cuisines") or []) if str(c).strip()]
    matched = [c for c in requested if c in available][:10]
    st.session_state["cuisines"] = matched
    if isinstance(raw.get("min_rating"), int | float):
        st.session_state["min_rating"] = float(raw["min_rating"])
    if isinstance(raw.get("preferences"), str):
        st.session_state["preferences"] = raw["preferences"][:MAX_PREFERENCES_CHARS]
    _queue_search(_payload_from_state())


def render_cuisine_shelf(city: str) -> None:
    _markup(cuisine_shelf_head_html(city))
    with st.container(key="pp_shelf_wrap"):
        _cuisine_shelf_component(height=CUISINE_SHELF_HEIGHT, key="pp_cuisine_shelf")


def render_home(metadata: dict[str, Any], busy: bool) -> dict[str, Any] | None:
    city = str(metadata.get("city", "Bangalore"))
    _markup(home_hero_html(city, int(metadata.get("row_count") or 0)))

    with st.container(key="pp_search"):
        _markup(
            '<h2 class="pp-search-title">Find your table</h2><p class="pp-search-sub">'
            "Your filters are kept exactly. Leave one on Any to include everything.</p>"
        )
        payload = render_form(metadata, busy)

    presets = _quick_presets(metadata)
    if presets:
        _markup('<div class="pp-presets-label">Popular searches</div>')
        cols = st.columns(len(presets))
        for idx, (col, (label, kwargs)) in enumerate(zip(cols, presets, strict=False)):
            col.button(
                label,
                key=f"preset_{idx}",
                width="stretch",
                on_click=_apply_preset,
                kwargs=kwargs,
            )

    render_cuisine_shelf(city)

    featured: list[dict[str, Any]] = metadata.get("featured") or []
    if featured:
        _markup(trending_html(featured, city))

    _markup(about_html(metadata))
    return payload


def render_results_page(metadata: dict[str, Any], busy: bool) -> dict[str, Any] | None:
    st.button("← Back to home", key="back_home", on_click=_go_home)
    with st.expander("Refine your search", icon=":material/tune:"):
        return render_form(metadata, busy)


def main() -> None:
    st.set_page_config(
        page_title=f"{BRAND} · Find restaurants you'll love",
        page_icon="🍽️",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    fonts = _FONT_PATH.read_text(encoding="utf-8") if _FONT_PATH.exists() else ""
    _markup(f"<style>{fonts}{_STYLES_PATH.read_text(encoding='utf-8')}</style>")
    _init_state()
    base_url = api_base_url()

    _markup(navbar_html("Bangalore", show_links=st.session_state["view"] == "home"))

    try:
        metadata = load_metadata(base_url)
    except ApiError as exc:
        st.error(f"We couldn't load PlatePick right now. {escape_markdown(exc.message)}")
        if st.button("Retry", icon=":material/refresh:"):
            load_metadata.clear()
            st.rerun()
        st.stop()

    _consume_shelf_selection(metadata)

    pending = st.session_state["pending_payload"]
    busy = pending is not None
    has_results = (
        busy or st.session_state["response"] is not None or st.session_state["error"] is not None
    )
    if st.session_state["view"] == "results" and not has_results:
        st.session_state["view"] = "home"

    if st.session_state["view"] == "results":
        payload = render_results_page(metadata, busy)
    else:
        payload = render_home(metadata, busy)

    if payload is not None:
        _queue_search(payload)
        st.rerun()

    if st.session_state["view"] == "results":
        if pending is not None:
            _markup(loading_html())
            try:
                st.session_state["response"] = ApiClient(base_url).get_recommendations(pending)
                st.session_state["error"] = None
            except ApiError as exc:
                st.session_state["response"] = None
                st.session_state["error"] = exc
            st.session_state["last_payload"] = pending
            st.session_state["pending_payload"] = None
            st.rerun()

        error: ApiError | None = st.session_state["error"]
        response: dict[str, Any] | None = st.session_state["response"]
        if error is not None:
            render_error(error)
        elif response is not None:
            render_results(response, metadata)

    _markup(footer_html())


if __name__ == "__main__":
    main()
