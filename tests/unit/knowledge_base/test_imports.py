"""A file of prepared cards becomes one draft, published whole or not at all."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from core.application.knowledge_base import draft_saving, drafts, imports, publication
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.types import create_type
from core.application.management.errors import (
    ServiceConflictError,
    ServiceForbiddenError,
    ServiceValidationError,
)
from tests.unit.knowledge_base import knowledge_world
from tests.unit.knowledge_base.knowledge_world import World, person, token_of

ADMIN, OPERATOR, VIEWER = (person(name) for name in ("anna", "oleg", "vera"))
FIELDS = [
    {"label": "Code", "key": "code", "kind": "text", "import_key": True},
    {"label": "Price", "key": "price", "kind": "number"},
    {"label": "Maker", "key": "maker", "kind": "text"},
]


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def base(world) -> str:
    raw = {"name": "Goods", "language": "en", "audience": "all_employees"}
    base_id = create_base(world.session, ADMIN, raw)["id"]
    create_type(world.session, ADMIN, base_id, {"name": "Product", "fields": FIELDS})
    return base_id


def line(code: str, price: object = 10, **card) -> dict:
    return {
        "title": f"Product {code}",
        "description": f"The product {code}.",
        "fields": {"code": code, "price": price},
        **card,
    }


def load(world, base, *lines, draft_id=None, who=OPERATOR, **settings) -> dict:
    first = {"file": {"type": "Product", **settings}}
    body = "\n".join(
        json.dumps(item) if isinstance(item, dict) else item for item in (first, *lines)
    )
    file = imports.read_file(body.encode())
    seen = world.storage.t["drafts"][draft_id]["revision"] if draft_id else None
    return imports.prepare_batch(
        world.session, who, base, file, draft_id=draft_id, expected_revision=seen
    )


def publish(world, base, answer, scope=ADMIN, **options):
    return publication.publish(
        world.session, scope, base, answer["draft_id"], answer["revision"], **options
    )


def values(world, base) -> dict[str, dict]:
    return {row["card_key"]: row["fields_jsonb"] for row in world.storage.published(base)}


def codes(answer) -> dict[int, list[str]]:
    return {item["line"]: [error["code"] for error in item["errors"]] for item in answer["errors"]}


def test_batch_with_error_publishes_nothing(world, base) -> None:
    rows = [line(f"0{number}") for number in range(5)]
    rows[2]["fields"]["price"] = "ten"
    answer = load(world, base, *rows)
    assert answer["cards"] == {"new": 4, "changed": 0, "unchanged": 0}
    # The first line describes the file, so the third card is line 4.
    assert codes(answer) == {4: ["invalid"]}
    assert answer["errors"][0]["errors"][0]["path"] == "fields.price"
    with pytest.raises(ServiceConflictError) as refused:
        publish(world, base, answer)
    assert refused.value.payload["code"] == "knowledge_batch_has_errors"
    assert refused.value.payload["lines"] == [4]
    assert values(world, base) == {}

    fixed = load(world, base, line("02", 12, line=4), draft_id=answer["draft_id"])
    assert fixed["draft_id"] == answer["draft_id"] and fixed["error_count"] == 0
    done = publish(world, base, fixed)
    assert done.snapshot_seq == 1 and len(done.cards) == 5
    assert values(world, base)["02"]["price"] == 12


@pytest.mark.parametrize("by_file", [True, False])
def test_a_line_left_out_lets_the_others_be_published(world, base, by_file: bool) -> None:
    answer = load(world, base, line("1"), "not json", line("3"))
    assert codes(answer) == {3: ["invalid"]}
    if by_file:
        answer = load(world, base, draft_id=answer["draft_id"], leave_out=[3])
    else:
        answer |= imports.leave_out_lines(world.session, OPERATOR, base, answer["draft_id"], [3])
    assert answer["error_count"] == 0
    assert len(publish(world, base, answer).cards) == 2


def test_corrected_lines_replace_no_newer_work_in_the_draft(world, base) -> None:
    """The lines were corrected for a draft somebody has corrected by hand since."""
    answer = load(world, base, line("1", 10), line("2", "?"))
    draft_id = answer["draft_id"]
    [card] = drafts.get_draft(world.session, ADMIN, base, draft_id)["cards"]
    by_hand = {**line("1", 15), "card_id": card["card_id"], "title": "Corrected by hand"}
    draft_saving.save_draft(
        world.session, ADMIN, base, [by_hand], draft_id=draft_id, expected_revision=1
    )
    body = "\n".join(json.dumps(item) for item in (line("1", 11, line=2), line("2", 20, line=3)))
    file = imports.read_file(('{"file": {"type": "Product"}}\n' + body).encode())
    for seen, error, code in (
        (1, ServiceConflictError, "knowledge_draft_changed"),
        (None, ServiceValidationError, "knowledge_draft_revision_required"),
    ):
        with pytest.raises(error) as refused:
            imports.prepare_batch(
                world.session, OPERATOR, base, file, draft_id=draft_id, expected_revision=seen
            )
        assert refused.value.payload["code"] == code
    [kept] = drafts.get_draft(world.session, ADMIN, base, draft_id)["cards"]
    assert kept["content"]["title"] == "Corrected by hand"
    assert kept["content"]["fields"]["price"] == 15


def test_a_card_saved_by_hand_answers_its_line(world, base) -> None:
    answer = load(world, base, line("1"), line("2", "?"))
    card = {**line("2"), "card_key": "2", "entity_type": "Product"}
    saved = draft_saving.save_draft(
        world.session, OPERATOR, base, [card], draft_id=answer["draft_id"], expected_revision=1
    )
    done = publication.publish(world.session, ADMIN, base, answer["draft_id"], saved.revision)
    assert len(done.cards) == 2


def test_a_key_is_a_text_and_finds_the_card_again(world, base) -> None:
    first = publish(world, base, load(world, base, line("00071", 10), line("71", 20)))
    assert values(world, base) == {
        "00071": {"code": "00071", "price": 10},
        "71": {"code": "71", "price": 20},
    }
    again = load(world, base, line("00071", 11), line("71", 20), line("8"))
    assert again["cards"] == {"new": 1, "changed": 1, "unchanged": 1}
    shown = drafts.get_draft(world.session, OPERATOR, base, again["draft_id"])["cards"]
    # What did not change is not in the draft at all.
    assert {card["card_key"] for card in shown} == {"00071", "8"}
    second = publish(world, base, again)
    assert second.cards[0]["card_id"] == first.cards[0]["card_id"]
    assert values(world, base)["00071"]["price"] == 11


def test_a_line_changes_only_what_it_names(world, base) -> None:
    card = line("1", tags=["blue"], description="Written by a person.")
    publish(world, base, load(world, base, card))
    answer = load(world, base, {"fields": {"code": "1", "price": 99}})
    assert answer["cards"]["changed"] == 1 and not answer["errors"]
    publish(world, base, answer)
    [row] = world.storage.published(base)
    assert row["content_jsonb"]["description"] == "Written by a person."
    assert row["content_jsonb"]["tags"] == ["blue"] and row["fields_jsonb"]["price"] == 99


def test_a_key_of_several_fields(world, base) -> None:
    key = ["maker", "code"]
    one = line("1", fields={"code": "1", "maker": "Acme Ltd", "price": 1})
    two = line("1", fields={"code": "1", "maker": "Bolt", "price": 2})
    publish(world, base, load(world, base, one, two, key=key))
    assert set(values(world, base)) == {"Acme-Ltd-1", "Bolt-1"}
    two["fields"]["price"] = 3
    incomplete = line("1")
    answer = load(world, base, two, incomplete, key=key)
    assert answer["cards"]["changed"] == 1
    assert codes(answer) == {3: ["incomplete_key"]}
    # By the code alone both cards fit.
    assert codes(load(world, base, line("1"), key=["code"])) == {2: ["ambiguous_key"]}
    assert codes(load(world, base, line("1"), key=["colour"])) == {2: ["unknown_field"]}


def test_two_lines_about_one_card_are_both_errors(world, base) -> None:
    answer = load(world, base, line("1", 1), line("2"), line("1", 2))
    assert codes(answer) == {2: ["duplicate"], 4: ["duplicate"]}
    answer = load(world, base, line("1", 2, line=2), draft_id=answer["draft_id"])
    assert answer["error_count"] == 0, "one line sent again settles both"


def test_without_a_key_nothing_is_guessed(world, base) -> None:
    create_type(world.session, ADMIN, base, {"name": "Note", "fields": []})
    note = {"title": "Pets", "description": "Dogs are welcome."}
    assert codes(load(world, base, note, type="Note")) == {2: ["required"]}
    with pytest.raises(ServiceValidationError) as refused:
        load(world, base, note, {**note, "title": "Cats"}, type="Note")
    assert refused.value.payload["errors"][0]["path"] == "file.key"
    answer = load(world, base, {**note, "card_key": "pets"}, type="Note")
    assert answer["cards"]["new"] == 1


def test_what_would_stop_publication_is_an_error_of_its_line(world, base) -> None:
    empty = {"title": "No text", "fields": {"code": "1"}}
    assert codes(load(world, base, empty)) == {2: ["required"]}
    unknown = line("2", colour="red")
    assert codes(load(world, base, unknown)) == {2: ["unknown_field"]}


def test_links_between_lines_also_to_one_with_an_error(world, base) -> None:
    second = line("2", relations=[{"kind": "related", "card_key": "1"}])
    answer = load(world, base, line("1", "?"), second)
    assert codes(answer) == {2: ["invalid"]}
    answer = load(world, base, line("1", 5, line=2), draft_id=answer["draft_id"])
    publish(world, base, answer)
    [link] = world.storage.t["relations"]
    keys = {card["id"]: card["card_key"] for card in world.storage.t["cards"].values()}
    assert (keys[link["source"]], keys[link["target"]]) == ("2", "1")


def test_a_character_the_database_refuses_is_an_error_of_its_line(world, base) -> None:
    answer = load(world, base, line("1"), line("2", description="cut\x00text"))
    [problem] = answer["errors"]
    assert (problem["line"], problem["title"]) == (3, "Product 2")
    assert "cannot be stored" in problem["errors"][0]["message"]
    with pytest.raises(ServiceValidationError, match="cannot be stored"):
        cards = [{"card_key": "a\x00b", "title": "One"}]
        draft_saving.save_draft(world.session, ADMIN, base, cards)


def test_a_missing_line_deletes_no_card(world, base) -> None:
    publish(world, base, load(world, base, line("1"), line("2"), line("3")))
    answer = load(world, base, line("1", 5), exported_on="2026-01-20")
    assert answer["missing_count"] == 2
    assert [card["title"] for card in answer["missing"]] == ["Product 2", "Product 3"]
    publish(world, base, answer, older_confirmed=True)
    assert len(values(world, base)) == 3


def test_a_file_older_than_the_published_cards_needs_a_word(world, base, monkeypatch) -> None:
    published = datetime(2026, 11, 30, 12, tzinfo=UTC)
    monkeypatch.setattr(knowledge_world, "NOW", published)
    publish(world, base, load(world, base, line("1"), line("2")))
    day = "2026-11-29"
    answer = load(world, base, line("1", 5), line("2"), exported_on=day)
    assert answer["older_cards"] == 1 and answer["exported_on"] == day
    with pytest.raises(ServiceConflictError) as refused:
        publish(world, base, answer)
    assert refused.value.payload["code"] == "knowledge_batch_older"
    # An assistant cannot give the word for the person, whatever it was allowed.
    token = token_of(ADMIN)
    with pytest.raises(ServiceConflictError):
        publish(world, base, answer, scope=token, older_confirmed=True)
    publish(world, base, answer, older_confirmed=True)
    assert values(world, base)["1"]["price"] == 5
    same_day = load(world, base, line("1", 6), exported_on="2026-11-30")
    assert same_day["older_cards"] == 0


def test_the_same_file_again_finds_its_draft(world, base) -> None:
    first = load(world, base, line("1"), line("2", "?"))
    again = load(world, base, line("1"), line("2", "?"))
    assert again["draft_id"] == first["draft_id"] and again["repeated"]
    assert codes(again) == codes(first)
    publish(world, base, load(world, base, draft_id=first["draft_id"], leave_out=[3]))
    nothing = load(world, base, line("1"))
    assert nothing["draft_id"] is None and nothing["status"] == "nothing_to_change"


def test_loading_needs_the_right_to_draft_and_leaves_no_file(world, base) -> None:
    with pytest.raises(ServiceForbiddenError):
        load(world, base, line("1"), who=VIEWER)
    answer = load(world, base, line("1"), line("2", "secret-price"))
    assert "secret-price" not in world.text_everywhere()
    drafts.discard_draft(
        world.session, OPERATOR, base, answer["draft_id"], expected_revision=answer["revision"]
    )
    assert world.storage.t["batches"] == {}


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (b"code;price\n1;2\n", "no_cards"),
        (b"PK\x03\x04\xff\xfe", "not_text"),
        (b'{"file": {"columns": []}}\n{"title": "A"}', "unknown_field"),
        (b'{"file": {}, "proposals": {}}\n{"title": "A"}', "unknown_field"),
        (b'{"file": {"exported_on": "yesterday"}}\n{"title": "A"}', "invalid"),
        (b'{"title": "A"}\n' * 10_001, "too_many"),
    ],
)
def test_another_kind_of_file_is_refused_whole(body: bytes, code: str) -> None:
    with pytest.raises(ServiceValidationError) as refused:
        imports.read_file(body)
    assert refused.value.payload["errors"][0]["code"] == code


def test_a_thousand_prices_arrive_as_they_were(world, base) -> None:
    prices = {f"{number:05d}": round(number * 1.37 + 0.01, 2) for number in range(1000)}
    answer = load(world, base, *(line(code, price) for code, price in prices.items()))
    assert answer["cards"]["new"] == 1000 and not answer["error_count"]
    publish(world, base, answer)
    assert {key: row["price"] for key, row in values(world, base).items()} == prices
