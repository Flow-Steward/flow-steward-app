"""Knowledge bases that come with an extension (ADR 0086 §13)."""

from __future__ import annotations

from typing import Any

import pytest

from core.application.knowledge_base import (
    draft_saving,
    publication,
    queries,
    removal,
    types,
)
from core.application.knowledge_base.bases import create_base, get_base, list_bases
from core.application.knowledge_base.package_format import base_snapshot, read_package
from core.application.knowledge_base.package_templates import list_templates
from core.application.knowledge_base.packages import (
    Package,
    base_id_of,
    bases_in_use,
    card_id_of,
    follow_extension,
    install_bases,
    remove_bases,
)
from core.application.knowledge_base.workflow_access import save_settings
from core.application.management.errors import (
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceValidationError,
)
from tests.support.knowledge_packages import TEMPLATE, base_files, card_file
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, World, person
from tests.unit.knowledge_base.system_example import ORDER, example

ADMIN, VIEWER = person("anna"), person("vera")
GUIDE = base_id_of(ACCOUNT, "acme.field-guide", "guide")


@pytest.fixture
def world() -> World:
    return World()


def _package(version: str = "1.0.0") -> Package:
    return Package(ACCOUNT, "acme.field-guide", version, "Acme")


def _snapshot(files: dict[str, str], **entry: Any) -> dict[str, Any]:
    snapshot, problems = base_snapshot("guide", files, entry)
    assert problems == []
    return snapshot


def _install(world: World, files: dict[str, str] | None = None, version: str = "1.0.0") -> str:
    snapshot = _snapshot(base_files() if files is None else files)
    with world.session() as storage:
        return install_bases(storage, _package(version), {"guide": snapshot})[0]


def _card(world: World, key: str) -> dict[str, Any]:
    return queries.get_card(world.session, ADMIN, GUIDE, card_id_of(GUIDE, key))


def _codes(files: dict[str, str], **entry: Any) -> set[tuple[str, str, str]]:
    return {
        (item.file, item.field, item.code)
        for item in read_package(files, entry).problems
        if item.level == "error"
    }


# -- installing --------------------------------------------------------------------------


def test_installing_publishes_a_base_nobody_edits(world: World) -> None:
    assert _install(world) == GUIDE

    base = get_base(world.session, ADMIN, GUIDE)
    assert (base["name"], base["origin"], base["read_only"]) == ("Field guide", "publisher", True)
    assert (base["publisher"], base["extension_version"]) == ("Acme", "1.0.0")
    assert (base["workflow_read"], base["workflow_update"]) == (False, False)
    # Whoever installs it decides who else reads it.
    assert base["audience"] == "administrators"
    assert list_bases(world.session, VIEWER) == []

    card = _card(world, "first-setup")
    assert card["description"] == "Turn it on."
    assert card["sources"][0]["url"] == "https://example.test/manual"
    assert (card["verified_on"], card["applies_to"]) == ("2026-12-01", "Field kit 2")
    assert card["fields"] == {"where": "Settings"}
    assert [item["title"] for item in card["relations"]] == ["No signal"]


def test_the_folder_of_the_describe_system_skill_goes_in_as_it_is(world: World) -> None:
    snapshot = _snapshot(example())
    with world.session() as storage:
        install_bases(storage, _package(), {"guide": snapshot})

    base = get_base(world.session, ADMIN, GUIDE)
    assert (base["kind"], base["name"]) == ("system", "Quillmere online shop")
    card = _card(world, "entity.order")
    assert card["standard"]["version"] == "system-knowledge/v1"
    assert card["verified_on"] == "2026-12-21"
    assert card["applies_to"] == "Quillmere online shop, production"
    assert card["relations"]


@pytest.mark.parametrize(
    "change",
    [
        lambda world: draft_saving.save_draft(world.session, ADMIN, GUIDE, [{"title": "Mine"}]),
        lambda world: publication.publish_cards(world.session, ADMIN, GUIDE, [{"title": "Mine"}]),
        lambda world: publication.unpublish(world.session, ADMIN, GUIDE, _key("no-signal")),
        lambda world: publication.restore(world.session, ADMIN, GUIDE, _key("no-signal"), 1),
        lambda world: removal.erase_card(world.session, ADMIN, GUIDE, _key("no-signal")),
        lambda world: removal.archive_base(world.session, ADMIN, GUIDE),
        lambda world: removal.delete_base(world.session, ADMIN, GUIDE),
        lambda world: types.create_type(world.session, ADMIN, GUIDE, {"name": "Mine"}),
        lambda world: types.delete_type(world.session, ADMIN, GUIDE, _setting(world)),
    ],
    ids=["draft", "publish", "unpublish", "restore", "erase", "archive", "delete", "type", "types"],
)
def test_no_one_changes_what_the_publisher_wrote(world: World, change) -> None:
    _install(world)
    with pytest.raises(ServiceForbiddenError) as refused:
        change(world)
    assert refused.value.payload["code"] == "knowledge_base_read_only"


def _key(key: str) -> str:
    return card_id_of(GUIDE, key)


def _setting(world: World) -> str:
    return next(iter(world.storage.t["types"]))


def test_the_administrator_still_decides_who_reads_it(world: World) -> None:
    _install(world)
    save_settings(world.session, ADMIN, GUIDE, {"audience": "all_employees"})
    assert [item["name"] for item in list_bases(world.session, VIEWER)] == ["Field guide"]
    with pytest.raises(ServiceValidationError) as refused:
        save_settings(world.session, ADMIN, GUIDE, {"name": "Ours"})
    assert refused.value.payload["errors"][0]["path"] == "name"


# -- updating ----------------------------------------------------------------------------


def test_an_update_replaces_the_content_as_one_publication(world: World) -> None:
    company = create_base(world.session, ADMIN, {"name": "Ours", "audience": "all_employees"})["id"]
    link = {"kind": "related", "card_id": card_id_of(GUIDE, "first-setup")}
    _install(world)
    save_settings(world.session, ADMIN, GUIDE, {"audience": "all_employees"})
    ours = publication.publish_cards(
        world.session,
        ADMIN,
        company,
        [{"title": "Our setup", "description": "Ask Ieva.", "relations": [link]}],
    ).cards[0]["card_id"]
    before = world.storage.t["bases"][GUIDE]["snapshot_seq"]

    files = base_files(
        {
            "first-setup": card_file("Hold the button.", type="Setting", fields={"where": "Top"}),
            "battery": card_file("Charge it at night.", title="Battery"),
        }
    )
    _install(world, files, "1.1.0")

    base = get_base(world.session, ADMIN, GUIDE)
    assert (base["extension_version"], base["audience"]) == ("1.1.0", "all_employees")
    assert base["card_count"] == 2
    assert world.storage.t["bases"][GUIDE]["snapshot_seq"] == before + 1
    changed = _card(world, "first-setup")
    assert (changed["description"], changed["revision"]) == ("Hold the button.", 2)
    with pytest.raises(ServiceNotFoundError):
        queries.get_card(world.session, VIEWER, GUIDE, card_id_of(GUIDE, "no-signal"))
    # The company's card still links to the publisher's one.
    links = queries.get_card(world.session, VIEWER, company, ours)["relations"]
    assert [item["title"] for item in links] == ["First setup"]


def test_the_same_content_publishes_nothing(world: World) -> None:
    _install(world)
    before = world.storage.t["bases"][GUIDE]["snapshot_seq"]
    _install(world, version="1.0.1")
    assert world.storage.t["bases"][GUIDE]["snapshot_seq"] == before
    assert get_base(world.session, ADMIN, GUIDE)["extension_version"] == "1.0.1"


def test_a_failed_update_leaves_the_previous_version(world: World) -> None:
    _install(world)
    world.storage.fail_on = "insert_revision"
    with pytest.raises(RuntimeError):
        _install(world, base_files({"first-setup": card_file("New")}), "2.0.0")
    world.storage.fail_on = None
    assert get_base(world.session, ADMIN, GUIDE)["extension_version"] == "1.0.0"
    assert _card(world, "first-setup")["description"] == "Turn it on."


def test_a_base_may_come_to_describe_another_system(world: World) -> None:
    snapshot = _snapshot(example())
    with world.session() as storage:
        install_bases(storage, _package(), {"guide": snapshot})
    files = {
        path.replace("system.quillmere-shop", "system.new-shop"): text.replace(
            "system.quillmere-shop", "system.new-shop"
        )
        for path, text in example().items()
    }
    _install(world, files, "2.0.0")
    assert _card(world, "system.new-shop")["title"] == "Quillmere online shop"


def test_a_base_the_new_version_lacks_goes_away(world: World) -> None:
    _install(world)
    with world.session() as storage:
        assert install_bases(storage, _package("2.0.0"), {}) == []
    assert list_bases(world.session, ADMIN, archived=True) == []


# -- disabling and uninstalling ----------------------------------------------------------


def test_a_disabled_extension_answers_nothing_until_it_is_enabled(world: World) -> None:
    _install(world)
    save_settings(world.session, ADMIN, GUIDE, {"audience": "all_employees"})
    world.storage.t["disabled"].append("acme.field-guide")
    with world.session() as storage:
        follow_extension(storage, _package())
    assert list_bases(world.session, VIEWER) == []
    # A new version of a disabled extension does not bring it back.
    _install(world, version="1.0.1")
    assert list_bases(world.session, VIEWER) == []
    world.storage.t["disabled"].clear()
    with world.session() as storage:
        follow_extension(storage, _package())
    assert [item["id"] for item in list_bases(world.session, VIEWER)] == [GUIDE]


def test_uninstalling_names_the_workflows_and_removes_the_base(world: World) -> None:
    _install(world)
    world.storage.t["uses"].append(("nightly", "search", GUIDE))
    with world.session() as storage:
        ((base, used),) = bases_in_use(storage, ACCOUNT, "acme.field-guide")
        assert (base["name"], [item["name"] for item in used]) == (
            "Field guide",
            ["Nightly report"],
        )
        assert remove_bases(storage, _package()) == 1
    assert world.storage.t["bases"] == {}
    # Kept, it would erase the base again when the extension is installed after a restore.
    assert world.storage.t["erasures"] == []
    assert _install(world) == GUIDE


# -- what a folder must say --------------------------------------------------------------


@pytest.mark.parametrize("missing", ["sources", "verified_on", "applies_to"])
def test_every_card_says_where_it_is_from_when_it_was_checked_and_for_what(missing) -> None:
    front = {"sources": None} if missing == "sources" else {}
    files = base_files({"one": card_file(**front)}, **({} if front else {missing: None}))
    assert _codes(files) == {("cards/one.md", missing, "required")}


def test_a_card_may_say_it_for_itself() -> None:
    files = base_files(
        {"one": card_file(verified_on="2026-11-30", applies_to="Field kit 1")},
        verified_on=None,
        applies_to=None,
    )
    card = read_package(files).cards["one"]
    assert (card.verified_on, card.applies_to) == ("2026-11-30", "Field kit 1")


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        (base_files(format="other"), ("knowledge-base.yaml", "format", "invalid")),
        (base_files(price="5"), ("knowledge-base.yaml", "price", "unknown_field")),
        (base_files(kind="system"), ("knowledge-base.yaml", "kind", "invalid")),
        (base_files(verified_on="soon"), ("knowledge-base.yaml", "verified_on", "invalid")),
        (base_files({"one": "No fields"}), ("cards/one.md", "", "invalid")),
        (base_files({"one": card_file(type="Trip")}), ("cards/one.md", "type", "not_found")),
        (
            base_files({"one": card_file(type="Setting")}),
            ("cards/one.md", "fields.where", "required"),
        ),
        (
            base_files({"one": card_file(sources=[{"file_id": "f1", "version": 1}])}),
            ("cards/one.md", "sources[0]", "invalid"),
        ),
        (
            base_files({"one": card_file(relations=[{"kind": "related", "card_key": "two"}])}),
            ("cards/one.md", "relations[0].card_key", "not_found"),
        ),
        (
            base_files({"one": card_file(relations=[{"kind": "ours", "card_key": "two"}])}),
            ("cards/one.md", "relations[0].kind", "invalid"),
        ),
        (
            {"knowledge-base.yaml": "a: &x [1]\nb: *x\n", "cards/one.md": card_file()},
            ("knowledge-base.yaml", "", "unreadable"),
        ),
    ],
)
def test_a_folder_that_cannot_be_published_whole_is_refused(files, expected) -> None:
    assert expected in _codes(files)


def test_an_incomplete_system_description_is_refused() -> None:
    files = {path: text for path, text in example().items() if path != ORDER}
    assert any(code == "not_found" for _file, _field, code in _codes(files))
    assert _codes({"knowledge-base.yaml": base_files()["knowledge-base.yaml"]}) == {
        ("cards", "", "required")
    }


# -- a structure to start from -----------------------------------------------------------


def test_a_structure_makes_an_ordinary_base_of_the_company(world: World) -> None:
    world.storage.t["templates"] = [
        {
            "extension_id": "acme.field-guide",
            "template_id": "partners",
            "publisher": "Acme",
            "projection_jsonb": TEMPLATE,
        }
    ]
    (offered,) = list_templates(world.session, ADMIN)
    assert offered["types"] == [{"name": "Partner", "fields": ["City"]}]
    with pytest.raises(ServiceForbiddenError):
        list_templates(world.session, VIEWER)

    plain = create_base(world.session, ADMIN, {"name": "Empty"})
    assert world.storage.types(plain["id"]) == []

    chosen = {"extension_id": "acme.field-guide", "template_id": "partners"}
    base = create_base(world.session, ADMIN, {"name": "Our partners", "template": chosen})
    assert (base["origin"], base["read_only"], base["extension_id"]) == ("company", False, "")
    assert base["starting_categories"] == ["Hotels", "Hotels / Pets"]
    (partner,) = world.storage.types(base["id"])
    types.delete_type(world.session, ADMIN, base["id"], partner["id"])

    with pytest.raises(ServiceNotFoundError):
        create_base(
            world.session, ADMIN, {"name": "X", "template": {**chosen, "template_id": "gone"}}
        )
