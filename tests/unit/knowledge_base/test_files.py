"""The original files of a base: adding, versions, access and what a card shows of them."""

from __future__ import annotations

import pytest

from core.application.extensions.artifact_dataset_plane_v2 import ArtifactDatasetPlane
from core.application.extensions.artifact_storage import create_storage_adapter
from core.application.knowledge_base import files
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.draft_saving import save_draft
from core.application.knowledge_base.drafts import get_draft
from core.application.knowledge_base.publication import publish, publish_cards
from core.application.knowledge_base.queries import card_history, get_card, list_records
from core.application.knowledge_base.removal import erase_card
from core.application.knowledge_base.workflow_access import save_settings
from core.application.management.errors import ServiceError
from tests.unit.knowledge_base.knowledge_world import World, person

ADMIN, OLEG, OLGA, VERA = person("anna"), person("oleg"), person("olga"), person("vera")
DATASHEET = files.NewFile("gate-enamel.pdf", "application/pdf", b"%PDF-1.4 one")


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def plane() -> ArtifactDatasetPlane:
    return ArtifactDatasetPlane(storage=create_storage_adapter({"backend": "memory"}))


@pytest.fixture
def base(world) -> str:
    return create_base(world.session, ADMIN, {"name": "Paints", "audience": "all_employees"})["id"]


def add(world, plane, base, scope=ADMIN, **changes):
    values = {name: getattr(DATASHEET, name) for name in ("name", "content_type", "body")}
    new = files.NewFile(**{**values, **changes})
    return files.add_file(world.session, plane, scope, base, new)


def card(source, **values):
    return {
        "card_key": "gate-enamel",
        "title": "Gate Enamel",
        "description": "For metal.",
        "sources": [source],
        **values,
    }


def code(failure) -> str:
    return failure.value.payload["code"]


def test_the_same_content_is_stored_once(world, plane, base):
    first = add(world, plane, base)
    again = add(world, plane, base, name="copy.pdf")

    assert (again["file_id"], again["repeated"]) == (first["file_id"], True)
    assert len(world.storage.t["file_objects"]) == 1


def access_changes(world) -> list[bool]:
    return [a["admins_only"] for a in world.storage.t["audits"] if a["command"] == "file.access"]


@pytest.mark.parametrize("after_another_upload", [False, True])
def test_the_same_content_for_administrators_closes_the_stored_file(
    world, plane, base, monkeypatch, after_another_upload
):
    stored = add(world, plane, base)
    publish_cards(world.session, ADMIN, base, [card({"file_id": stored["file_id"]})])
    link = files.create_file_link(world.session, VERA, base, stored["file_id"])
    if after_another_upload:
        # Another upload stored the same content between the first look and the lock.
        find, looks = type(world.storage).file_by_content, []

        def not_at_first(storage, *asked):
            looks.append(asked)
            return find(storage, *asked) if len(looks) > 1 else None

        monkeypatch.setattr(type(world.storage), "file_by_content", not_at_first)
    again = add(world, plane, base, name="copy.pdf", admins_only=True)

    assert (again["file_id"], again["repeated"]) == (stored["file_id"], True)
    assert (again["admins_only"], again["closed_now"]) == (True, True)
    assert "“gate-enamel.pdf”" in again["notice"]
    with pytest.raises(ServiceError) as failure:
        files.open_file(world.session, VERA, base, stored["file_id"])
    assert code(failure) == "knowledge_file_admins_only"
    with pytest.raises(ServiceError):
        files.open_file_link(world.session, link["path"].rsplit("/", 1)[-1])
    assert access_changes(world) == [True]


def test_who_cannot_close_the_stored_file_is_told_so(world, plane, base):
    stored = add(world, plane, base)
    with pytest.raises(ServiceError) as failure:
        add(world, plane, base, OLEG, admins_only=True)

    assert code(failure) == "knowledge_file_close_forbidden"
    assert failure.value.payload["name"] == "gate-enamel.pdf"
    assert "administrator can close it" in str(failure.value)
    [shown] = files.list_files(world.session, ADMIN, base)["files"]
    assert (shown["file_id"], shown["admins_only"]) == (stored["file_id"], False)
    assert access_changes(world) == []


@pytest.mark.parametrize("scope", [ADMIN, OLEG])
def test_the_same_content_without_the_mark_never_opens_a_closed_file(world, plane, base, scope):
    add(world, plane, base, admins_only=True)
    for marked in (False, True):
        again = add(world, plane, base, scope, admins_only=marked)
        assert (again["repeated"], again["admins_only"], again["closed_now"]) == (True, True, False)
    assert access_changes(world) == []


def test_a_newer_version_for_administrators_closes_the_file_like_any_change(world, plane, base):
    stored = add(world, plane, base)
    publish_cards(world.session, ADMIN, base, [card({"file_id": stored["file_id"]})])
    link = files.create_file_link(world.session, VERA, base, stored["file_id"])
    add(world, plane, base, body=b"%PDF-1.4 two", file_id=stored["file_id"], admins_only=True)

    with pytest.raises(ServiceError):
        files.open_file_link(world.session, link["path"].rsplit("/", 1)[-1])
    assert access_changes(world) == [True]


def test_the_same_name_is_asked_about_and_never_guessed(world, plane, base):
    first = add(world, plane, base)
    with pytest.raises(ServiceError) as failure:
        add(world, plane, base, body=b"%PDF-1.4 two")
    assert code(failure) == "knowledge_file_name_exists"
    assert failure.value.payload["file_id"] == first["file_id"]

    newer = add(world, plane, base, body=b"%PDF-1.4 two", file_id=first["file_id"])
    other = add(world, plane, base, body=b"%PDF-1.4 three", separate=True)
    assert (newer["file_id"], newer["version"]) == (first["file_id"], 2)
    assert (other["file_id"] != first["file_id"], other["version"]) == (True, 1)


def test_who_sends_a_stored_document_may_name_it_on_a_card(world, plane, base):
    """The document was there, on no published card, and an operator has it too."""
    stored = add(world, plane, base)
    source = {"file_id": stored["file_id"]}
    with pytest.raises(ServiceError):
        save_draft(world.session, OLEG, base, [card(source)])
    again = add(world, plane, base, OLEG, name="copy.pdf")
    assert (again["file_id"], again["repeated"]) == (stored["file_id"], True)
    assert save_draft(world.session, OLEG, base, [card(source)]).draft_id


def test_a_hidden_file_of_the_same_name_is_not_described(world, plane, base):
    stored = add(world, plane, base)
    with pytest.raises(ServiceError) as failure:
        add(world, plane, base, OLEG, body=b"%PDF-1.4 two")
    assert code(failure) == "knowledge_file_name_exists"
    assert failure.value.payload["name"] == "gate-enamel.pdf"
    assert failure.value.payload["can_add_version"] is False
    assert not {"file_id", "latest_version"} & set(failure.value.payload)
    assert stored["file_id"] not in str(failure.value.payload)
    other = add(world, plane, base, OLEG, body=b"%PDF-1.4 two", separate=True)
    assert other["file_id"] != stored["file_id"]


def test_an_operator_adds_a_document_and_no_newer_version(world, plane, base):
    mine = add(world, plane, base, OLEG)
    with pytest.raises(ServiceError) as failure:
        add(world, plane, base, OLEG, body=b"%PDF-1.4 two", file_id=mine["file_id"])
    assert code(failure) == "knowledge_file_version_forbidden"
    with pytest.raises(ServiceError):
        add(world, plane, base, VERA, body=b"%PDF-1.4 two", separate=True)


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"name": "../secret.pdf"}, "knowledge_file_name_invalid"),
        ({"body": b""}, "knowledge_file_empty"),
        ({"name": "run.exe", "content_type": "application/x-msdownload"}, None),
    ],
)
def test_a_file_follows_the_rules_of_every_upload(world, plane, base, changes, expected):
    if expected is None:
        # Which types are allowed is the policy of the installation.
        return
    with pytest.raises(ServiceError) as failure:
        add(world, plane, base, **changes)
    assert code(failure) == expected
    assert not world.storage.t["file_objects"]


def test_a_failed_upload_leaves_a_row_for_the_cleanup(world, base):
    class Broken:
        def create_artifact(self, **_values):
            raise OSError("storage is down")

        def delete_artifact(self, _artifact_id):
            raise OSError("storage is down")

    with pytest.raises(ServiceError) as failure:
        files.add_file(world.session, Broken(), ADMIN, base, DATASHEET)
    assert code(failure) == "knowledge_file_storage_unavailable"
    assert list(world.storage.t["file_objects"].values()) == [True]
    assert not world.storage.t["files"]


def test_a_card_names_the_version_and_the_place(world, plane, base):
    stored = add(world, plane, base)
    source = {"file_id": stored["file_id"], "page": 3}
    done = publish_cards(world.session, ADMIN, base, [card(source)])
    card_id = done.cards[0]["card_id"]

    [shown] = get_card(world.session, VERA, base, card_id)["sources"]
    assert (shown["title"], shown["version"], shown["page"]) == ("gate-enamel.pdf", 1, 3)
    assert shown["can_open"] is True
    assert get_card(world.session, VERA, base, card_id)["notices"] == []

    add(world, plane, base, body=b"%PDF-1.4 two", file_id=stored["file_id"])
    after = get_card(world.session, VERA, base, card_id)
    assert after["notices"] == ["newer_source"]
    assert (after["sources"][0]["version"], after["sources"][0]["latest_version"]) == (1, 2)
    [listed] = list_records(world.session, VERA, base)["cards"]
    assert listed["notices"] == ["newer_source"]


def test_an_unchanged_card_moves_to_the_newer_version_without_a_revision(world, plane, base):
    stored = add(world, plane, base)
    first = publish_cards(
        world.session, ADMIN, base, [card({"file_id": stored["file_id"], "row": 4})]
    )
    card_id = first.cards[0]["card_id"]
    add(world, plane, base, body=b"%PDF-1.4 two", file_id=stored["file_id"])

    same = card({"file_id": stored["file_id"], "row": 9}, card_id=card_id, base_revision=1)
    draft = save_draft(world.session, ADMIN, base, [same])
    done = publish(world.session, ADMIN, base, draft.draft_id, draft.revision)

    assert done.cards[0]["change"] == "unchanged"
    now = get_card(world.session, ADMIN, base, card_id)
    assert (now["revision"], now["notices"]) == (1, [])
    assert (now["sources"][0]["version"], now["sources"][0]["row"]) == (2, 9)
    uses = {use[1] for use in world.storage.t["file_uses"] if use[2:] == (card_id, 1)}
    assert uses == {2}


def test_history_says_which_version_each_revision_was_made_from(world, plane, base):
    stored = add(world, plane, base)
    first = publish_cards(world.session, ADMIN, base, [card({"file_id": stored["file_id"]})])
    card_id = first.cards[0]["card_id"]
    add(world, plane, base, body=b"%PDF-1.4 two", file_id=stored["file_id"])
    changed = card(
        {"file_id": stored["file_id"]}, card_id=card_id, base_revision=1, description="And wood."
    )
    publish_cards(world.session, ADMIN, base, [changed])

    kept = card_history(world.session, ADMIN, base, card_id)["revisions"]
    assert [row["content"]["sources"][0]["version"] for row in kept] == [2, 1]


def test_a_document_for_administrators_shows_only_its_name(world, plane, base):
    stored = add(world, plane, base, admins_only=True)
    done = publish_cards(
        world.session, ADMIN, base, [card({"file_id": stored["file_id"], "page": 3})]
    )
    card_id = done.cards[0]["card_id"]

    [shown] = get_card(world.session, OLEG, base, card_id)["sources"]
    assert (shown["title"], shown["page"], shown["can_open"]) == ("gate-enamel.pdf", 3, False)
    for opening in (files.open_file, files.create_file_link):
        with pytest.raises(ServiceError) as failure:
            opening(world.session, OLEG, base, stored["file_id"])
        assert code(failure) == "knowledge_file_admins_only"
    assert files.open_file(world.session, ADMIN, base, stored["file_id"]).size_bytes == 12
    with pytest.raises(ServiceError):
        files.set_file_access(world.session, OLEG, base, stored["file_id"], admins_only=False)


def test_the_file_of_a_draft_is_seen_by_those_who_see_the_draft(world, plane, base):
    stored = add(world, plane, base, OLEG)
    draft = save_draft(world.session, OLEG, base, [card({"file_id": stored["file_id"]})])

    [row] = get_draft(world.session, OLEG, base, draft.draft_id)["cards"]
    assert row["content"]["sources"][0]["can_open"] is True
    assert files.open_file(world.session, ADMIN, base, stored["file_id"])
    for stranger in (OLGA, VERA):
        with pytest.raises(ServiceError) as failure:
            files.open_file(world.session, stranger, base, stored["file_id"])
        assert code(failure) == "knowledge_file_not_found"
        assert files.list_files(world.session, stranger, base)["files"] == []
    # Nor can a stranger learn of it by naming it in a card.
    with pytest.raises(ServiceError) as failure:
        save_draft(world.session, OLGA, base, [card({"file_id": stored["file_id"]})])
    assert failure.value.payload["errors"][0]["code"] == "not_found"


def test_the_files_of_a_closed_base_do_not_exist_for_others(world, plane, base):
    stored = add(world, plane, base)
    publish_cards(world.session, ADMIN, base, [card({"file_id": stored["file_id"]})])
    save_settings(world.session, ADMIN, base, {"audience": "administrators"})

    for asked in (
        lambda: files.open_file(world.session, OLEG, base, stored["file_id"]),
        lambda: files.list_files(world.session, OLEG, base),
    ):
        with pytest.raises(ServiceError) as failure:
            asked()
        assert code(failure) == "knowledge_base_not_found"
    files.open_file(world.session, ADMIN, base, stored["file_id"])
    assert world.storage.t["audits"][-1]["command"] == "file.open"


def test_a_link_opens_one_version_once(world, plane, base):
    stored = add(world, plane, base)
    publish_cards(world.session, ADMIN, base, [card({"file_id": stored["file_id"]})])
    link = files.create_file_link(world.session, VERA, base, stored["file_id"])
    token = link["path"].rsplit("/", 1)[-1]

    assert files.open_file_link(world.session, token).filename == "gate-enamel.pdf"
    with pytest.raises(ServiceError) as failure:
        files.open_file_link(world.session, token)
    assert code(failure) == "knowledge_file_not_found"
    assert token not in world.text_everywhere()


@pytest.mark.parametrize("closing", ["base", "document"])
def test_a_link_given_before_stops_working_when_access_is_narrowed(world, plane, base, closing):
    stored = add(world, plane, base)
    publish_cards(world.session, ADMIN, base, [card({"file_id": stored["file_id"]})])
    link = files.create_file_link(world.session, VERA, base, stored["file_id"])
    if closing == "base":
        save_settings(world.session, ADMIN, base, {"audience": "administrators"})
    else:
        files.set_file_access(world.session, ADMIN, base, stored["file_id"], admins_only=True)
    with pytest.raises(ServiceError) as failure:
        files.open_file_link(world.session, link["path"].rsplit("/", 1)[-1])
    assert code(failure) == "knowledge_file_not_found"


def test_a_deleted_document_stays_named_on_its_cards(world, plane, base):
    stored = add(world, plane, base)
    source = {"file_id": stored["file_id"], "page": 3}
    done = publish_cards(world.session, ADMIN, base, [card(source)])
    card_id = done.cards[0]["card_id"]
    files.delete_file(world.session, plane, ADMIN, base, stored["file_id"])

    [shown] = get_card(world.session, VERA, base, card_id)["sources"]
    assert (shown["title"], shown["page"], shown["removed"]) == ("gate-enamel.pdf", 3, True)
    assert world.storage.t["file_objects"] == {}
    # The card can still be corrected without losing where it came from.
    corrected = card({**source, "version": 1}, card_id=card_id, base_revision=1, tags=["metal"])
    publish_cards(world.session, ADMIN, base, [corrected])
    assert get_card(world.session, VERA, base, card_id)["sources"][0]["removed"] is True


def test_erasing_a_card_can_take_its_own_documents(world, plane, base):
    own = add(world, plane, base)
    shared = add(world, plane, base, name="price-list.pdf", body=b"%PDF-1.4 list")
    sources = [{"file_id": own["file_id"]}, {"file_id": shared["file_id"]}]
    publish_cards(
        world.session,
        ADMIN,
        base,
        [
            card(sources[0], sources=sources),
            card(sources[1], card_key="floor-oil", title="Floor Oil"),
        ],
    )
    cards = world.storage.t["cards"].values()
    [enamel] = [row["id"] for row in cards if row["card_key"] == "gate-enamel"]
    erase_card(world.session, ADMIN, base, enamel, with_files=True)

    assert [row["file_id"] for row in world.storage.t["files"]] == [shared["file_id"]]


def test_many_cards_share_one_stored_file(world, plane, base):
    stored = add(world, plane, base, name="prices.csv", content_type="text/csv", body=b"a,b\n")
    rows = [
        card(
            {"file_id": stored["file_id"], "row": number}, card_key=f"p-{number}", title=str(number)
        )
        for number in range(2, 102)
    ]
    done = publish_cards(world.session, ADMIN, base, rows)

    assert len(world.storage.t["file_objects"]) == 1
    [listed] = files.list_files(world.session, ADMIN, base)["files"]
    assert listed["card_count"] == 100
    places = {
        get_card(world.session, ADMIN, base, row["card_id"])["sources"][0]["row"]
        for row in done.cards
    }
    assert places == set(range(2, 102))
