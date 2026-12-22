import math

from app.data.tags import derive_tags


def test_rest_type_and_listing_tags() -> None:
    tags = derive_tags("Bar, Casual Dining", ["Dine-out", "Buffet"], False, True)

    assert tags == ["family_friendly", "nightlife", "buffet", "table_booking"]


def test_quick_service_and_delivery() -> None:
    assert derive_tags("Quick Bites", ["Delivery"], True, False) == ["quick_service", "delivery"]


def test_matching_is_case_insensitive() -> None:
    assert derive_tags(" cafe ", ["CAFES"], False, False) == ["cafe"]


def test_missing_rest_type_is_ignored() -> None:
    assert derive_tags(None, [], False, False) == []
    assert derive_tags(math.nan, ["Desserts"], False, False) == ["desserts"]
