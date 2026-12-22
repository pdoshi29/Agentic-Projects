"""Restaurant tag vocabulary shared by ingestion and filtering."""

from collections.abc import Iterable

QUICK_SERVICE = "quick_service"
FAMILY_FRIENDLY = "family_friendly"
FINE_DINING = "fine_dining"
CAFE = "cafe"
NIGHTLIFE = "nightlife"
BUFFET = "buffet"
DESSERTS = "desserts"
DELIVERY = "delivery"
TABLE_BOOKING = "table_booking"

ALL_TAGS: tuple[str, ...] = (
    QUICK_SERVICE,
    FAMILY_FRIENDLY,
    FINE_DINING,
    CAFE,
    NIGHTLIFE,
    BUFFET,
    DESSERTS,
    DELIVERY,
    TABLE_BOOKING,
)

# Matched case-insensitively against the comma-separated parts of `rest_type`.
REST_TYPE_TAGS: dict[str, tuple[str, ...]] = {
    "quick bites": (QUICK_SERVICE,),
    "takeaway": (QUICK_SERVICE,),
    "food court": (QUICK_SERVICE,),
    "kiosk": (QUICK_SERVICE,),
    "food truck": (QUICK_SERVICE,),
    "casual dining": (FAMILY_FRIENDLY,),
    "dhaba": (FAMILY_FRIENDLY,),
    "fine dining": (FINE_DINING,),
    "cafe": (CAFE,),
    "bar": (NIGHTLIFE,),
    "pub": (NIGHTLIFE,),
    "lounge": (NIGHTLIFE,),
    "microbrewery": (NIGHTLIFE,),
    "club": (NIGHTLIFE,),
    "dessert parlor": (DESSERTS,),
    "bakery": (DESSERTS,),
    "sweet shop": (DESSERTS,),
    "confectionery": (DESSERTS,),
}

# Matched case-insensitively against `listed_in(type)` values.
LISTING_TYPE_TAGS: dict[str, tuple[str, ...]] = {
    "buffet": (BUFFET,),
    "cafes": (CAFE,),
    "desserts": (DESSERTS,),
    "drinks & nightlife": (NIGHTLIFE,),
    "pubs and bars": (NIGHTLIFE,),
}


def derive_tags(
    rest_type: object,
    listing_types: Iterable[str],
    online_order: bool,
    book_table: bool,
) -> list[str]:
    tags: set[str] = set()

    rest_type_text = rest_type if isinstance(rest_type, str) else ""
    for part in rest_type_text.split(","):
        tags.update(REST_TYPE_TAGS.get(part.strip().lower(), ()))
    for listing in listing_types:
        tags.update(LISTING_TYPE_TAGS.get(listing.strip().lower(), ()))
    if online_order:
        tags.add(DELIVERY)
    if book_table:
        tags.add(TABLE_BOOKING)

    return [tag for tag in ALL_TAGS if tag in tags]
