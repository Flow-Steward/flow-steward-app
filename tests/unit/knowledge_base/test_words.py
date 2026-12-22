"""Which passages are asked for, and that no card with enough words is missed."""

from __future__ import annotations

from itertools import combinations

import pytest

from core.application.knowledge_base.search import beside_catalogue
from core.application.knowledge_base.words import at_least, steps


def _fits(query: str, present: set[str]) -> bool:
    return any(
        all(term.strip("() ") in present for term in part.split("&")) for part in query.split("|")
    )


def test_all_the_words_are_asked_for_first_and_then_fewer() -> None:
    assert list(steps(0, 0.5)) == []
    assert list(steps(1, 0.5)) == [1]
    assert list(steps(5, 0.5)) == [5, 4, 3]
    # A long question goes down in a few steps, and always to the least that counts.
    assert list(steps(24, 0.5)) == [24, 18, 12]
    assert list(steps(9, 0.5)) == [9, 7, 5]


def test_the_query_names_each_combination_while_they_are_few() -> None:
    assert at_least(["a", "b", "c"], 2) == "((a) & (b)) | ((a) & (c)) | ((b) & (c))"
    assert at_least(["a", "b"], 2) == "((a) & (b))"


@pytest.mark.parametrize("needed", [12, 18, 24])
def test_a_long_question_lets_others_through_but_misses_nobody(needed: int) -> None:
    terms = [f"w{number:02d}{'x' * (number % 5)}" for number in range(24)]
    query = at_least(terms, needed)
    assert query.count("|") < 70
    for start in range(24):
        present = {terms[(start + step * 5) % 24] for step in range(needed)}
        assert len(present) == needed and _fits(query, present)


def test_every_combination_is_found_by_a_reduced_query() -> None:
    terms = [chr(97 + number) for number in range(10)]
    query = at_least(terms, 5)
    assert all(_fits(query, set(chosen)) for chosen in combinations(terms, 5))


def _ranked(*names: str) -> list[tuple[str, list[str]]]:
    return [(name, ["meaning"]) for name in names]


def test_a_catalogue_leaves_places_for_the_other_cards_that_were_found() -> None:
    goods = [f"g{number}" for number in range(10)]
    ranked = beside_catalogue(_ranked(*goods, "rule", "other", "third"), {"rule", "other", "third"})
    names = [name for name, _signals in ranked]
    assert names[:7] == ["g0", "g1", "g2", "rule", "other", "g3", "g4"]
    assert sorted(names) == sorted([*goods, "rule", "other", "third"])
    # Those already among the first five keep their places.
    kept = _ranked("g0", "rule", "g1", "g2", "g3", "g4", "other")
    assert [name for name, _s in beside_catalogue(kept, {"rule", "other"})][:6] == [
        "g0",
        "rule",
        "g1",
        "g2",
        "other",
        "g3",
    ]
    assert beside_catalogue(_ranked(*goods), set()) == _ranked(*goods)
