"""Reading cards, exact lists and the outcomes of a search (ADR 0086 §6, §7, §10)."""

from __future__ import annotations

import pytest

from core.application.knowledge_base import publication
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.queries import card_history, get_card, list_records
from core.application.knowledge_base.search import fuse, search
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.snapshots import encode_cursor
from core.application.knowledge_base.workflow_access import save_settings
from core.application.management.errors import (
    ServiceConflictError,
    ServiceError,
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceValidationError,
)
from tests.unit.knowledge_base.knowledge_world import World, person

ADMIN, OPERATOR, VIEWER = (person(name) for name in ("anna", "oleg", "vera"))
OFF = lambda _account, _text: QueryVector(SemanticState.OFF)  # noqa: E731
ON = lambda _account, _text: QueryVector(SemanticState.ON, (1.0,))  # noqa: E731


@pytest.fixture
def world() -> World:
    return World()


def _base(world: World, audience: str = "all_employees", name: str = "Services") -> str:
    return create_base(world.session, ADMIN, {"name": name, "audience": audience})["id"]


def _publish(world: World, base: str, title: str, text: str = "Text", **more) -> str:
    card = {"title": title, "description": text, **more}
    return publication.publish_cards(world.session, ADMIN, base, [card]).cards[0]["card_id"]


def _token(scope, **changes):
    token = {"auth_source": "pat", "credential_id": "pat:7", "token_scopes": {"knowledge.read"}}
    return scope.model_copy(update={**token, **changes})


def _code(refused) -> str:
    return refused.value.payload["code"]


def test_page_two_pins_data_but_rechecks_access(world: World) -> None:
    base = _base(world)
    first, second = _publish(world, base, "A", "old"), _publish(world, base, "B", "old")
    page = list_records(world.session, VIEWER, base, limit=1)
    assert [card["card_id"] for card in page["cards"]] == [first]
    assert page["total"] == 2
    _publish(world, base, "B", "new", card_id=second)
    again = list_records(world.session, VIEWER, base, limit=1, cursor=page["next_cursor"])
    assert [(c["card_id"], c["summary"]) for c in again["cards"]] == [(second, "old")]
    assert again["next_cursor"] is None
    assert again["snapshot"] == page["snapshot"]
    save_settings(world.session, ADMIN, base, {"audience": "administrators"})
    with pytest.raises(ServiceNotFoundError):
        list_records(world.session, VIEWER, base, limit=1, cursor=page["next_cursor"])


def test_a_withdrawn_card_leaves_the_pages_still_to_come(world: World) -> None:
    base = _base(world)
    _publish(world, base, "A")
    second = _publish(world, base, "B")
    page = list_records(world.session, VIEWER, base, limit=1)
    publication.unpublish(world.session, ADMIN, base, second)
    assert (
        list_records(world.session, VIEWER, base, limit=1, cursor=page["next_cursor"])["cards"]
        == []
    )


def test_a_cursor_belongs_to_its_reader_and_its_list(world: World) -> None:
    base, other = _base(world), _base(world, name="Other")
    for name in "AB":
        _publish(world, base, name)
    cursor = list_records(world.session, VIEWER, base, limit=1)["next_cursor"]
    for scope, where, more in (
        (OPERATOR, base, {}),
        (VIEWER, other, {}),
        (VIEWER, base, {"sort": "-title"}),
        (VIEWER, base, {"filters": {"tag": "x"}}),
    ):
        with pytest.raises(ServiceValidationError) as refused:
            list_records(world.session, scope, where, limit=1, cursor=cursor, **more)
        assert _code(refused) == "knowledge_cursor_invalid"
    for broken in ("", "x", "bm90IGpzb24", encode_cursor("1", "a", "2")):
        if not broken:
            continue
        with pytest.raises(ServiceValidationError):
            list_records(world.session, VIEWER, base, cursor=broken)
    world.storage.t["snapshots"].clear()
    with pytest.raises(ServiceConflictError) as expired:
        list_records(world.session, VIEWER, base, limit=1, cursor=cursor)
    assert _code(expired) == "knowledge_cursor_expired"


def test_a_cited_revision_is_never_shown_as_the_current_text(world: World) -> None:
    base = _base(world)
    card_id = _publish(world, base, "Pets", "old")
    current = get_card(world.session, VIEWER, base, card_id, revision=1)
    assert (current["status"], current["description"]) == ("current", "old")
    assert current["path"].endswith(f"/cards/{card_id}?revision=1")
    _publish(world, base, "Pets", "new", card_id=card_id)
    replaced = get_card(world.session, VIEWER, base, card_id, revision=1)
    assert (replaced["status"], replaced["current_revision"]) == ("replaced", 2)
    assert "description" not in replaced
    assert get_card(world.session, VIEWER, base, card_id)["description"] == "new"
    publication.unpublish(world.session, ADMIN, base, card_id)
    with pytest.raises(ServiceNotFoundError) as gone:
        get_card(world.session, VIEWER, base, card_id, revision=1)
    assert _code(gone) == "knowledge_card_withdrawn"


def test_reading_a_closed_base_is_recorded_without_content(world: World) -> None:
    closed, opened = _base(world, "operators"), _base(world)
    secret = _publish(world, closed, "Margins", "forty percent")
    _publish(world, opened, "Pets", "dogs")
    world.storage.t["audits"].clear()
    get_card(world.session, _token(OPERATOR), closed, secret)
    list_records(world.session, OPERATOR, closed)
    search(world.session, OPERATOR, "forty", embed=OFF)
    card_history(world.session, OPERATOR, closed, secret)
    assert [(a["how"], a["credential"]) for a in world.storage.t["audits"]] == [
        ("get", "pat:7"),
        ("list", ""),
        ("search", ""),
        ("history", ""),
    ]
    assert all(a["card_ids"] == [secret] for a in world.storage.t["audits"])
    assert "forty" not in repr(world.storage.t["audits"])
    world.storage.t["audits"].clear()
    list_records(world.session, OPERATOR, opened)
    search(world.session, OPERATOR, "dogs", embed=OFF)
    assert world.storage.t["audits"] == []


def test_a_closed_read_that_cannot_be_recorded_is_refused(world: World) -> None:
    closed = _base(world, "operators")
    card_id = _publish(world, closed, "Margins", "forty percent")
    world.storage.fail_on = "audit"
    for read in (
        lambda: get_card(world.session, OPERATOR, closed, card_id),
        lambda: list_records(world.session, OPERATOR, closed),
        lambda: search(world.session, OPERATOR, "forty", embed=OFF),
    ):
        with pytest.raises(ServiceError) as refused:
            read()
        assert (refused.value.status_code, _code(refused)) == (503, "knowledge_read_not_recorded")


def test_nothing_found_no_access_and_failure_are_three_answers(world: World) -> None:
    closed = _base(world, "administrators")
    _publish(world, closed, "Margins", "forty percent")
    nothing = search(world.session, VIEWER, "forty percent", embed=OFF)
    assert (nothing["status"], nothing["results"]) == ("not_found", [])
    assert "Margins" not in repr(nothing) and closed not in repr(nothing)
    with pytest.raises(ServiceNotFoundError):
        search(world.session, VIEWER, "forty", embed=OFF, base_ids=[closed])
    with pytest.raises(ServiceForbiddenError):
        search(
            world.session,
            _token(VIEWER, allowed_project_ids=frozenset({"1"})),
            "forty",
            embed=OFF,
        )

    def broken():
        raise RuntimeError("database is down")

    with pytest.raises(RuntimeError):
        search(broken, VIEWER, "forty", embed=OFF)
    for question in ("", "   ", "x" * 501):
        with pytest.raises(ServiceValidationError):
            search(world.session, VIEWER, question, embed=OFF)


def test_a_result_can_be_cited(world: World) -> None:
    base = _base(world)
    source = {"title": "Rules 2026", "url": "https://example.com/rules"}
    card_id = _publish(world, base, "Pets", "Dogs stay free", sources=[source])
    [hit] = search(world.session, VIEWER, "dogs", embed=OFF)["results"]
    assert (hit["base_id"], hit["card_id"], hit["revision"]) == (base, card_id, 1)
    assert hit["base_name"] == "Services"
    assert hit["path"] == f"/knowledge/{base}/cards/{card_id}?revision=1"
    assert hit["passage"]["text"] == "Dogs stay free"
    assert hit["sources"][0]["title"] == "Rules 2026"
    assert hit["matched_by"] == ["words"]


def test_warnings_say_when_meaning_was_not_searched(world: World) -> None:
    base = _base(world)
    _publish(world, base, "Pets", "Dogs")
    codes = lambda embed: [  # noqa: E731
        w["code"] for w in search(world.session, VIEWER, "cats", embed=embed)["warnings"]
    ]
    assert codes(OFF) == ["semantic_off"]
    assert codes(lambda *_: QueryVector(SemanticState.UNAVAILABLE)) == ["semantic_unavailable"]
    assert codes(ON) == []
    world.storage.waiting = 3
    assert codes(ON) == ["semantic_indexing"]


def test_a_question_without_an_answer_is_kept_for_administrators(world: World) -> None:
    base = _base(world)
    _publish(world, base, "Pets", "Dogs")
    search(world.session, VIEWER, "dogs", embed=OFF)
    search(world.session, VIEWER, "parking", embed=OFF)
    assert [q["question"] for q in world.storage.t["unanswered"]] == ["parking"]


def test_a_question_no_workflow_answers_is_kept_even_when_cards_match(world: World) -> None:
    base = _base(world)
    _publish(world, base, "Pets", "Dogs")
    question = "How many dogs came in July?"
    found = search(world.session, VIEWER, "dogs", embed=OFF, no_workflow=True)
    search(world.session, VIEWER, question, embed=OFF, no_workflow=True)
    assert found["status"] == "found"
    assert [q["question"] for q in world.storage.t["unanswered"]] == ["dogs", question]


def test_nothing_is_sent_to_the_provider_for_a_refused_question(world: World) -> None:
    closed = _base(world, "administrators")
    asked: list[str] = []

    def embed(_account, text):
        asked.append(text)
        return QueryVector(SemanticState.OFF)

    with pytest.raises(ServiceNotFoundError):
        search(world.session, VIEWER, "margins", embed=embed, base_ids=[closed])
    assert asked == []


def test_signals_are_joined_by_position() -> None:
    assert fuse({"words": ["a", "b"], "meaning": ["b", "c"], "relation": ["d"]}) == [
        ("b", ["words", "meaning"]),
        ("a", ["words"]),
        ("c", ["meaning"]),
        ("d", ["relation"]),
    ]
    assert fuse({}) == []


def test_history_keeps_a_withdrawn_card_for_administrators(world: World) -> None:
    base = _base(world)
    card_id = _publish(world, base, "Pets", "old")
    _publish(world, base, "Pets", "new", card_id=card_id)
    rows = card_history(world.session, OPERATOR, base, card_id)["revisions"]
    assert [(row["revision"], row["current"]) for row in rows] == [(2, True), (1, False)]
    with pytest.raises(ServiceForbiddenError):
        card_history(world.session, VIEWER, base, card_id)
    publication.unpublish(world.session, ADMIN, base, card_id)
    with pytest.raises(ServiceNotFoundError):
        card_history(world.session, OPERATOR, base, card_id)
    assert card_history(world.session, ADMIN, base, card_id)["published_revision"] is None
