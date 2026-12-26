"""The text returned with a hit."""

from __future__ import annotations

from core.application.knowledge_base.context import CONTEXT_BUDGET, passage_with_neighbours


def _passages(*sizes: int) -> list[dict]:
    return [
        {"ordinal": n, "heading": f"H{n}", "body": str(n) * size} for n, size in enumerate(sizes)
    ]


def test_neighbours_are_added_while_they_fit() -> None:
    whole = passage_with_neighbours(_passages(10, 10, 10), 1)
    assert whole == {
        "heading": "H0",
        "text": "0000000000\n\nH1\n\n1111111111\n\nH2\n\n2222222222",
        "complete": True,
    }


def test_the_hit_itself_is_always_there_and_the_budget_holds() -> None:
    part = passage_with_neighbours(_passages(1500, 1500, 900, 1500), 2)
    assert part["heading"] == "H2"
    assert "2" * 900 in part["text"] and "1" not in part["text"]
    assert not part["complete"]
    assert len(part["text"]) <= CONTEXT_BUDGET + 10


def test_an_unknown_passage_starts_from_the_beginning() -> None:
    assert passage_with_neighbours(_passages(5), 7)["text"] == "00000"
    assert passage_with_neighbours([], 0)["text"] == ""


def test_budget_includes_the_heading_between_passages_in_either_direction() -> None:
    for hit in (0, 1):
        assert not passage_with_neighbours(_passages(150, 145), hit, budget=300)["complete"]
        assert passage_with_neighbours(_passages(150, 145), hit, budget=301)["complete"]
