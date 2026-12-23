"""A system description on real PostgreSQL: import, search, filters, marks and export."""

from __future__ import annotations

import base64
import threading

import psycopg
import pytest

from core.application.knowledge_base import drafts, publication
from core.application.knowledge_base.bases import create_base, list_bases
from core.application.knowledge_base.draft_saving import save_draft
from core.application.knowledge_base.export import export_base
from core.application.knowledge_base.queries import describe_base, get_card, list_records
from core.application.knowledge_base.search import search
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.system_import import import_system
from core.application.management.errors import ServiceConflictError
from tests.integration._knowledge_world import knowledge_database
from tests.unit.knowledge_base.knowledge_world import person
from tests.unit.knowledge_base.system_example import (
    CUSTOMER,
    RELATION,
    changed,
    example,
    import_seen,
    zipped,
)

pytestmark = pytest.mark.integration

ADMIN, VIEWER = person("anna"), person("vera")
ASSISTANT = ADMIN.model_copy(
    update={"auth_source": "pat", "token_scopes": frozenset({"knowledge.read"})}
)


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


@pytest.fixture
def base(database):
    raw = {"name": "The shop", "audience": "all_employees", "kind": "system"}
    yield create_base(database.session, ADMIN, raw)["id"]
    database.query("DELETE FROM knowledge_bases")


def _publish(database, base: str, files: dict[str, str]) -> dict[str, str]:
    made = import_seen(database.session, ADMIN, base, files=files)
    publication.publish(database.session, ADMIN, base, made["draft_id"], 1)
    return {card["card_key"]: card["change"] for card in made["cards"]}


def _keys(database, base: str, who=VIEWER, **filters) -> set[str]:
    rows = list_records(database.session, who, base, filters=filters)["cards"]
    return {row["card_key"] for row in rows}


def _found(database, base: str, question: str) -> set[str]:
    off = lambda _account, _text: QueryVector(SemanticState.OFF)  # noqa: E731
    answer = search(database.session, VIEWER, question, embed=off, base_ids=[base])
    return {item["title"] for item in answer["results"]}


def test_a_description_lives_in_the_database(database, base: str) -> None:
    files = example()
    assert set(_publish(database, base, files).values()) == {"new"}

    view = describe_base(database.session, VIEWER, base)["system"]
    system = get_card(database.session, VIEWER, base, view["card_id"])
    assert view["manifest"] == system["standard"]["manifest"]
    [listed] = list_bases(database.session, VIEWER)
    assert listed["system_card"] == {"card_id": view["card_id"], "card_key": system["card_key"]}
    assert view["manifest"]["system"] == "system.quillmere-shop"
    assert _keys(database, base, entity_type="entity") == {"entity.order", "entity.customer"}
    assert _keys(database, base, entity_type="Measure or rule") == {"rule.weekly-sales"}

    # Only the values of the card say this, not its text.
    assert "Customer" in _found(database, base, "blocked")

    _name, _media, archive = export_base(database.session, VIEWER, base, "folder")
    sent = base64.b64encode(archive).decode()
    again = import_system(database.session, ADMIN, base, archive=sent)
    assert {card["change"] for card in again["cards"]} == {"unchanged"}


def test_a_missing_card_is_marked_searched_by_nobody_and_comes_back(database, base: str) -> None:
    files = example()
    _publish(database, base, files)
    fewer = {name: text for name, text in files.items() if name != RELATION}
    changes = _publish(database, base, fewer)
    assert changes["relation.order-customer"] == "absent"

    assert _keys(database, base, review="absent") == {"relation.order-customer"}
    assert "relation.order-customer" in _keys(database, base)
    assert "relation.order-customer" not in _keys(database, base, who=ASSISTANT)
    title = next(
        line.removeprefix("title: ")
        for line in files[RELATION].splitlines()
        if line.startswith("title: ")
    )
    assert title not in _found(database, base, title)

    [own] = publication.publish_cards(
        database.session,
        ADMIN,
        base,
        [
            {
                "card_key": "guide",
                "title": "Guide",
                "description": "Text",
                "relations": [{"kind": "related", "card_key": "relation.order-customer"}],
            }
        ],
    ).cards
    for who, titles in ((ADMIN, [title]), (ASSISTANT, [])):
        links = get_card(database.session, who, base, own["card_id"])["relations"]
        assert [link["title"] for link in links] == titles

    renamed = changed(files, CUSTOMER, "title: Customer\n", "title: Buyer\n")
    changes = _publish(database, base, renamed)
    assert changes["relation.order-customer"] == "changed"
    assert changes["entity.customer"] == "changed"
    assert _keys(database, base, review="absent") == set()
    assert title in _found(database, base, title)
    assert len(_keys(database, base)) == len(files)


# -- an import from an old tab ------------------------------------------------------------


def _check(database, base: str, files: dict[str, str]) -> dict:
    return import_system(database.session, ADMIN, base, files=files)["seen"]


def _save(database, base: str, files: dict[str, str], seen: dict) -> dict:
    return import_system(database.session, ADMIN, base, files=files, save=True, seen=seen)


def _refused(database, base: str, files: dict[str, str], seen: dict) -> str:
    with pytest.raises(ServiceConflictError) as error:
        _save(database, base, files, seen)
    assert error.value.payload["code"] == "knowledge_import_changed"
    return error.value.payload["changed"]


def _titles(database, base: str, draft_id: str) -> dict[str, str]:
    """The cards of the draft, as its page shows them."""
    draft = drafts.get_draft(database.session, ADMIN, base, draft_id)
    return {card["card_key"]: card["content"]["title"] for card in draft["cards"]}


def _correct(database, base: str, draft_id: str, revision: int, title: str) -> int:
    shown = drafts.get_draft(database.session, ADMIN, base, draft_id)["cards"]
    card = next(item for item in shown if item["card_key"] == "entity.customer")
    named = {"card_id": card["card_id"], "title": title}
    named["description"] = card["content"]["description"]
    corrected = save_draft(
        database.session, ADMIN, base, [named], draft_id=draft_id, expected_revision=revision
    )
    return corrected.revision


def test_an_old_tab_empties_no_draft_that_appeared_since(database, base: str) -> None:
    files = example()
    old_tab = _check(database, base, files)
    assert old_tab["draft"] == "none"
    made = _save(database, base, files, old_tab)["draft_id"]
    _correct(database, base, made, 1, "Buyer")
    waiting = _titles(database, base, made)
    assert waiting["entity.customer"] == "Buyer" and len(waiting) == 6

    for _again in range(2):
        assert _refused(database, base, files, old_tab) == "draft"
    assert _titles(database, base, made) == waiting
    assert [item["id"] for item in drafts.list_drafts(database.session, ADMIN, base)] == [made]


@pytest.mark.parametrize("meanwhile", ["corrected", "submitted", "returned", "discarded"])
def test_an_old_tab_replaces_only_the_draft_it_showed(database, base: str, meanwhile: str) -> None:
    files = example()
    made = import_seen(database.session, ADMIN, base, files=files)["draft_id"]
    if meanwhile == "returned":
        drafts.submit_draft(database.session, ADMIN, base, made, expected_revision=1)
    old_tab = _check(database, base, files)
    if meanwhile == "corrected":
        _correct(database, base, made, 1, "Buyer")
    elif meanwhile == "submitted":
        drafts.submit_draft(database.session, ADMIN, base, made, expected_revision=1)
    elif meanwhile == "returned":
        drafts.return_draft(
            database.session, ADMIN, base, made, comment="Which plan?", expected_revision=1
        )
    else:
        drafts.discard_draft(database.session, ADMIN, base, made, expected_revision=1)
    left = _titles(database, base, made)

    assert _refused(database, base, files, old_tab) == "draft"
    assert _titles(database, base, made) == left
    assert len(left) == (0 if meanwhile == "discarded" else 6)
    # Whoever has seen how it is now decides about it.
    again = _save(database, base, files, _check(database, base, files))["draft_id"]
    assert _titles(database, base, again)["entity.customer"] == "Customer"
    assert _titles(database, base, made) == {}


def test_nothing_changed_so_the_new_draft_takes_the_place(database, base: str) -> None:
    files = example()
    first = import_seen(database.session, ADMIN, base, files=files)["draft_id"]
    seen = _check(database, base, files)
    second = _save(database, base, files, seen)["draft_id"]
    assert second != first and len(_titles(database, base, second)) == 6
    assert _titles(database, base, first) == {}
    # The same request once more would empty the draft it has just made.
    assert _refused(database, base, files, seen) == "draft"
    assert len(_titles(database, base, second)) == 6


def test_only_the_folder_that_was_checked_is_saved(database, base: str) -> None:
    """The same cards change in both folders, so only what they say tells them apart."""
    published = example()
    _publish(database, base, published)
    checked = changed(published, CUSTOMER, "title: Customer\n", "title: Buyer\n")
    waiting = _save(database, base, checked, _check(database, base, checked))["draft_id"]
    left = _titles(database, base, waiting)
    seen = _check(database, base, checked)

    other = changed(published, CUSTOMER, "title: Customer\n", "title: Client\n")
    assert _refused(database, base, other, seen) == "folder"
    assert _titles(database, base, waiting) == left
    assert left["entity.customer"] == "Buyer"
    [only] = drafts.list_drafts(database.session, ADMIN, base)
    assert (only["id"], only["status"]) == (waiting, "open")

    # The order of the files and the way they are packed say nothing about what is in them.
    archive = zipped(dict(reversed(checked.items())), "copy/")
    saved = import_system(database.session, ADMIN, base, archive=archive, save=True, seen=seen)[
        "draft_id"
    ]
    assert _titles(database, base, saved) == left


def test_a_card_published_after_the_check_is_shown_before_it_is_replaced(
    database, base: str
) -> None:
    files = example()
    _publish(database, base, files)
    renamed = changed(files, CUSTOMER, "title: Customer\n", "title: Buyer\n")
    old_tab = _check(database, base, renamed)
    shown = list_records(database.session, ADMIN, base)["cards"]
    ids = {row["card_key"]: row["card_id"] for row in shown}
    customer = get_card(database.session, ADMIN, base, ids["entity.customer"])
    text = {"title": "Client", "description": customer["description"]}
    publication.publish_cards(
        database.session, ADMIN, base, [{"card_id": customer["card_id"], **text}]
    )

    assert _refused(database, base, renamed, old_tab) == "cards"
    assert drafts.list_drafts(database.session, ADMIN, base) == []
    now = import_system(database.session, ADMIN, base, files=renamed)
    entry = next(item for item in now["cards"] if item["card_key"] == "entity.customer")
    assert entry["corrected_here"] is True
    assert _save(database, base, renamed, now["seen"])["draft_id"]


def test_an_import_waits_for_a_correction_that_is_being_saved(database, base: str) -> None:
    files = example()
    made = import_seen(database.session, ADMIN, base, files=files)["draft_id"]
    seen = _check(database, base, files)
    answers: list[object] = []

    def save() -> None:
        try:
            answers.append(_save(database, base, files, seen)["draft_id"])
        except ServiceConflictError as error:
            answers.append(error.payload["code"])

    with psycopg.connect(database.dsn) as person_saving:
        person_saving.execute(
            "UPDATE knowledge_drafts SET revision = revision + 1 WHERE id = %s", (made,)
        )
        importing = threading.Thread(target=save)
        importing.start()
        importing.join(timeout=2)
        assert importing.is_alive(), "it waits for the row of the draft"
        person_saving.commit()
    importing.join(timeout=30)
    assert answers == ["knowledge_import_changed"]
    assert len(_titles(database, base, made)) == 6
