import pytest

from app.services.preferences import extract_preference_tags, extract_preferences


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("family-friendly dinner", ["family_friendly"]),  # EC-PREF-01
        ("quick service takeaway", ["quick_service"]),
        ("with kids and home delivery", ["family_friendly", "delivery"]),  # EC-PREF-02
        ("cozy café with wifi", ["cafe"]),
        ("romantic fine dining, book a table", ["fine_dining", "table_booking"]),
        ("craft beer pub and desserts", ["nightlife", "desserts"]),
        ("unlimited buffet", ["buffet"]),
    ],
)
def test_extracts_positive_preference_tags(text: str, expected: list[str]) -> None:
    assert extract_preference_tags(text) == expected


@pytest.mark.parametrize(
    ("text", "expected_pos", "expected_neg"),
    [
        ("family friendly, no buffet", ("family_friendly",), ("buffet",)),  # EC-PREF-03
        ("not a bar, cozy cafe", ("cafe",), ("nightlife",)),
        ("avoid fast service, romantic dinner", ("fine_dining",), ("quick_service",)),
        ("don't want delivery", (), ("delivery",)),
        ("without kids", (), ("family_friendly",)),
    ],
)
def test_negated_preferences_are_not_boosted(
    text: str,
    expected_pos: tuple[str, ...],
    expected_neg: tuple[str, ...],
) -> None:
    signals = extract_preferences(text)

    assert signals.preferred_tags == expected_pos
    assert signals.negated_tags == expected_neg


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "   ",
        "!!! ??? 🍕🔥",  # EC-PREF-08
        "sasta aur accha",  # EC-PREF-07
        "rooftop with live music and valet parking",  # EC-PREF-04
    ],
)
def test_unmapped_or_empty_preferences_return_no_tags(text: str | None) -> None:
    assert extract_preference_tags(text) == []
