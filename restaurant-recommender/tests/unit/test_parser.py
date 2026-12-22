import json
from typing import Any

import pytest

from app.llm.client import LLMError
from app.llm.parser import MAX_EXPLANATION_CHARS, ground, parse_llm_output
from app.models.restaurant import Candidate, Restaurant


def make_candidate(rid: str, name: str | None = None, rating: float | None = 4.0) -> Candidate:
    restaurant = Restaurant(
        restaurant_id=rid,
        name=name or f"Place {rid}",
        address="1 Road",
        location="BTM",
        city="Bangalore",
        cuisines=["chinese"],
        cuisines_display="Chinese",
        rating=rating,
        votes=100,
        cost_for_two=500,
    )
    return Candidate(restaurant=restaurant, score=0.5)


CANDIDATES = [make_candidate(f"r_{i}") for i in range(1, 7)]


def reply(*items: dict[str, Any], summary: str | None = "Good picks.") -> str:
    return json.dumps({"recommendations": list(items), "summary": summary})


def rec(rid: str, rank: Any = None, explanation: Any = "Fits well.") -> dict[str, Any]:
    return {"restaurant_id": rid, "rank": rank, "explanation": explanation}


def ids(raw: str, top_k: int = 3) -> list[str]:
    result = ground(parse_llm_output(raw), CANDIDATES, top_k)
    return [r.restaurant.restaurant_id for r in result.recommendations]


# --------------------------------------------------------------------------- parsing


def test_valid_reply_is_parsed() -> None:  # EC-PAR-01
    output = parse_llm_output(reply(rec("r_1", 1), rec("r_2", 2)))

    assert [r.restaurant_id for r in output.recommendations] == ["r_1", "r_2"]
    assert output.summary == "Good picks."


@pytest.mark.parametrize(
    "wrapped",
    [
        "```json\n{body}\n```",
        "```\n{body}\n```",
        "Here are my picks:\n{body}\nHope this helps!",
    ],
)
def test_fences_and_surrounding_text_are_stripped(wrapped: str) -> None:  # EC-PAR-02
    raw = wrapped.replace("{body}", reply(rec("r_1", 1)))

    assert parse_llm_output(raw).recommendations[0].restaurant_id == "r_1"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "no json here",
        '{"recommendations": [{"restaurant_id": "r_1",}]}',  # trailing comma
        "{'recommendations': []}",  # single quotes
        '{"recommendations": [{"restaurant_id": "r_1"}',  # unclosed
        '["r_1", "r_2"]',
        '{"picks": [{"restaurant_id": "r_1"}]}',  # EC-PAR-04: wrong key
        '{"recommendations": "r_1"}',
    ],
)
def test_unusable_replies_raise_invalid_response(raw: str) -> None:  # EC-PAR-03
    with pytest.raises(LLMError) as exc_info:
        parse_llm_output(raw)

    assert exc_info.value.kind == "invalid_response"
    assert exc_info.value.raw_response == raw or raw == ""


def test_lenient_fields() -> None:  # EC-PAR-11, EC-PAR-18
    raw = json.dumps(
        {
            "recommendations": [
                {"id": "r_1", "rank": "1", "explanation": "A", "extra": True},
                {"restaurant_id": "r_2", "rank": "first", "explanation": 42},
                "not an object",
            ],
            "summary": ["not", "a", "string"],
            "confidence": 0.9,
        }
    )

    output = parse_llm_output(raw)

    assert [(r.restaurant_id, r.rank, r.explanation) for r in output.recommendations] == [
        ("r_1", 1, "A"),
        ("r_2", None, None),
    ]
    assert output.summary is None


# --------------------------------------------------------------------------- grounding


def test_invented_ids_are_dropped() -> None:  # EC-PAR-05
    result = ground(parse_llm_output(reply(rec("r_999", 1), rec("r_2", 2))), CANDIDATES, 1)

    assert [r.restaurant.restaurant_id for r in result.recommendations] == ["r_2"]
    assert result.dropped_ids == ["r_999"]


def test_all_invalid_ids_raise_ungrounded() -> None:  # EC-PAR-07
    with pytest.raises(LLMError) as exc_info:
        ground(parse_llm_output(reply(rec("r_998"), rec("r_999"))), CANDIDATES, 3)

    assert exc_info.value.kind == "ungrounded"


def test_empty_recommendation_list_raises_ungrounded() -> None:
    with pytest.raises(LLMError, match="no restaurants"):
        ground(parse_llm_output(reply()), CANDIDATES, 3)


def test_duplicates_keep_first_occurrence() -> None:  # EC-PAR-08
    raw = reply(rec("r_2", 1, "First"), rec("r_2", 2, "Again"), rec("r_3", 3))
    result = ground(parse_llm_output(raw), CANDIDATES, 2)

    assert [r.restaurant.restaurant_id for r in result.recommendations] == ["r_2", "r_3"]
    assert result.recommendations[0].explanation == "First"


def test_more_than_top_k_is_truncated() -> None:  # EC-PAR-09
    assert ids(reply(*(rec(f"r_{i}", i) for i in range(1, 7))), top_k=3) == ["r_1", "r_2", "r_3"]


def test_distinct_ranks_reorder_the_list() -> None:  # EC-PAR-11
    assert ids(reply(rec("r_3", 3), rec("r_1", 1), rec("r_2", 2))) == ["r_1", "r_2", "r_3"]


@pytest.mark.parametrize(
    "ranks",
    [(1, 1, 3), (None, None, None), (2, None, 1)],
)
def test_duplicate_or_missing_ranks_keep_list_order(ranks: tuple[Any, ...]) -> None:
    raw = reply(rec("r_3", ranks[0]), rec("r_1", ranks[1]), rec("r_2", ranks[2]))

    assert ids(raw) == ["r_3", "r_1", "r_2"]


def test_fewer_than_top_k_is_topped_up_from_candidates() -> None:  # EC-PAR-10
    result = ground(parse_llm_output(reply(rec("r_4", 1, "Top pick."))), CANDIDATES, 3)

    assert [r.restaurant.restaurant_id for r in result.recommendations] == ["r_4", "r_1", "r_2"]
    assert [r.from_llm for r in result.recommendations] == [True, False, False]
    assert result.recommendations[1].explanation.startswith("Rated 4.0/5")


@pytest.mark.parametrize("explanation", [None, "", "   "])
def test_missing_explanation_uses_template(explanation: Any) -> None:  # EC-PAR-12
    result = ground(parse_llm_output(reply(rec("r_1", 1, explanation))), CANDIDATES, 1)

    item = result.recommendations[0]
    assert item.from_llm is False
    assert item.explanation == "Rated 4.0/5 across 100 votes, serves Chinese, about ₹500 for two."


def test_long_explanation_and_summary_are_truncated() -> None:  # EC-PAR-13
    raw = reply(rec("r_1", 1, "word " * 200), summary="s " * 400)
    result = ground(parse_llm_output(raw), CANDIDATES, 1)

    assert len(result.recommendations[0].explanation) == MAX_EXPLANATION_CHARS
    assert result.summary is not None and len(result.summary) <= 500


def test_exact_unique_name_is_accepted_instead_of_id() -> None:  # EC-PAR-06
    candidates = [make_candidate("r_a", "Meghana Foods"), make_candidate("r_b", "Empire")]

    result = ground(parse_llm_output(reply(rec("meghana foods", 1))), candidates, 1)

    assert result.recommendations[0].restaurant.restaurant_id == "r_a"


def test_ambiguous_name_is_dropped() -> None:
    candidates = [
        make_candidate("r_a", "Cafe Coffee Day"),
        make_candidate("r_b", "Cafe Coffee Day"),
    ]

    with pytest.raises(LLMError):
        ground(parse_llm_output(reply(rec("Cafe Coffee Day", 1))), candidates, 1)


def test_facts_come_from_candidates_not_llm_text() -> None:  # EC-PAR-14
    raw = reply({"restaurant_id": "r_1", "rank": 1, "explanation": "x", "rating": 1.0})

    result = ground(parse_llm_output(raw), CANDIDATES, 1)

    assert result.recommendations[0].restaurant.rating == 4.0


def test_blank_summary_becomes_none() -> None:  # EC-PAR-16
    result = ground(parse_llm_output(reply(rec("r_1", 1), summary="  ")), CANDIDATES, 1)

    assert result.summary is None
