"""A price list that is replaced: what happens to cards whose rows stayed as they were, came
back, or were withdrawn by a person."""

from __future__ import annotations

import pytest

from core.application.extensions.artifact_dataset_plane_v2 import ArtifactDatasetPlane
from core.application.extensions.artifact_storage import create_storage_adapter
from core.application.knowledge_base.drafts import discard_draft, remove_from_draft
from core.application.knowledge_base.publication import publish, publish_cards, unpublish
from core.application.knowledge_base.queries import get_card
from core.application.orchestration import knowledge_base_step_runtime as runtime
from tests.unit.knowledge_base.knowledge_world import ACCOUNT
from tests.unit.knowledge_base.test_sync import ADMIN, Source, hotel, source

__all__ = ["source"]
FILE = {"sync_set": "files", "record_key": "path", "full_list": False}


@pytest.fixture
def prices(source: Source, monkeypatch) -> Source:
    """The same list as a file, loaded again with each new version."""
    plane = ArtifactDatasetPlane(storage=create_storage_adapter({"backend": "memory"}))
    monkeypatch.setattr(runtime, "plane_from_state_or_env", lambda _state: plane)
    owner = {"account_id": ACCOUNT, "project_id": source.world.job["project_id"]}

    def load(body: str, name: str = "prices.xlsx") -> dict:
        stored, _meta = plane.create_artifact(
            owner_scope=owner,
            run_id="job-1",
            step_id="",
            filename=name,
            content_type="text/csv",
            body=body.encode(),
        )
        changes = source.compared()["result"]
        files = source.step(
            "compare", {"f": [{"path": name, "body": body}]}, records="state.f", **FILE
        )["result"]["to_write"]
        state = {
            "file": {"artifact_id": stored.artifact_id},
            "changes": changes,
            "texts": source.describe(changes),
            "read": files[0] if files else {"sync_set": "files", "key": name, "hash": "same"},
        }
        saved = source.step(
            "save_draft",
            state,
            comparison="state.changes",
            texts="state.texts",
            completes="state.read",
            original={"file": "state.file", "first_row": 2},
            **source.save,
        )
        assert saved["ok"], saved
        if not source.publishes:
            return saved["result"]
        done = source.step("publish", {"saved": saved["result"]}, draft="state.saved")
        assert done["ok"], done
        return done["result"]

    source.load = load  # type: ignore[attr-defined]
    return source


def _card(source: Source, title: str) -> dict:
    return get_card(source.world.session, ADMIN, source.base, source.card_id(title))


def _place(card: dict) -> tuple[int, int, int]:
    [original] = [item for item in card["sources"] if item.get("file_id")]
    return card["revision"], original["version"], original["row"]


def test_an_unchanged_row_names_the_newer_file_without_a_new_revision(prices: Source) -> None:
    prices.load("march")
    assert _place(_card(prices, "Hotel 3")) == (1, 1, 4)

    # One price is new, and a row above the others is gone.
    prices.rows = [hotel(2, price_eur=5), *prices.rows[2:]]
    prices.compare["full_list"] = False
    prices.load("april")

    assert _place(_card(prices, "Hotel 2")) == (2, 2, 2)
    assert _place(_card(prices, "Hotel 3")) == (1, 2, 3)
    assert _card(prices, "Hotel 3")["notices"] == []
    # The row that is in the new file no more still names the old one.
    assert _place(_card(prices, "Hotel 1")) == (1, 1, 2)
    assert _card(prices, "Hotel 1")["notices"] == ["newer_source"]


def test_a_file_with_the_same_rows_moves_all_references_and_publishes_nothing(
    prices: Source,
) -> None:
    prices.load("march")
    done = prices.load("march, formatted")
    assert done["status"] == "nothing"
    assert {_place(_card(prices, title))[:2] for title in prices.cards()} == {(1, 2)}


def test_the_references_move_with_the_publication_and_also_in_a_waiting_draft(
    prices: Source,
) -> None:
    prices.load("march")
    prices.publishes = False
    prices.rows[0] = hotel(1, price_eur=5)
    prices.load("april")
    assert _place(_card(prices, "Hotel 3"))[:2] == (1, 1)
    # Before anybody publishes, the file comes once more.
    saved = prices.load("april, formatted")
    session = prices.world.session
    publish(session, ADMIN, prices.base, saved["draft_id"], prices.revision(saved["draft_id"]))
    assert _place(_card(prices, "Hotel 1"))[:2] == (2, 3)
    assert _place(_card(prices, "Hotel 3"))[:2] == (1, 3)


def test_an_older_draft_does_not_move_a_reference_back(prices: Source) -> None:
    prices.load("march")
    prices.load("april")
    session, storage = prices.world.session, prices.world.storage
    row = storage.revision(prices.card_id("Hotel 3"), 1)
    [source_now] = row["content_jsonb"]["sources"]
    card = {
        "card_id": prices.card_id("Hotel 3"),
        "title": "Hotel 3",
        "description": row["content_jsonb"]["description"],
        "sources": [{**source_now, "version": 1}],
        "base_revision": 1,
    }
    publish_cards(session, ADMIN, prices.base, [card])
    assert _place(_card(prices, "Hotel 3"))[:2] == (1, 2)


def test_a_link_that_a_person_added_stays_beside_the_file(prices: Source) -> None:
    prices.load("march")
    card_id = prices.card_id("Hotel 1")
    [original] = prices.world.storage.revision(card_id, 1)["content_jsonb"]["sources"]
    link = {"title": "Photos", "url": "https://example.com/1"}
    mine = {"card_id": card_id, "title": "Hotel 1", "description": "Mine.", "base_revision": 1}
    publish_cards(prices.world.session, ADMIN, prices.base, [{**mine, "sources": [original, link]}])
    prices.rows[0] = hotel(1, price_eur=5)
    prices.load("april")
    sources = _card(prices, "Hotel 1")["sources"]
    assert [item["title"] for item in sources] == ["prices.xlsx", "Photos"]


def test_a_record_that_comes_back_changed_keeps_what_people_added(source: Source) -> None:
    source.run()
    session = source.world.session
    card_id, neighbour = source.card_id("Hotel 5"), source.card_id("Hotel 6")
    mine = {
        "card_id": card_id,
        "title": "Hotel 5",
        "description": "Mine.",
        "tags": ["sea"],
        "relations": [{"kind": "related", "card_id": neighbour}],
        "base_revision": 1,
    }
    publish_cards(session, ADMIN, source.base, [mine])
    source.rows.pop(4)
    source.run()
    assert "Hotel 5" not in source.cards()

    source.rows.append(hotel(5, price_eur=7))
    source.save["card"] = {"title": "name", "fields": {"price": "price_eur"}}
    source.run()

    card = get_card(session, ADMIN, source.base, card_id)
    assert (card["tags"], len(card["relations"])) == (["sea"], 1)
    assert card["fields"] == {"city": "Nida", "price": 7, "pets": "Allowed"}
    assert source.run()["status"] == "nothing"


def test_a_card_withdrawn_while_it_waited_does_not_come_back(source: Source) -> None:
    source.run()
    source.publishes = False
    source.rows[0], source.rows[1] = hotel(1, price_eur=5), hotel(2, price_eur=6)
    source.run()
    unpublish(source.world.session, ADMIN, source.base, source.card_id("Hotel 1"))

    assert source.compared()["result"]["counts"]["withdrawn"] == 1
    source.publishes = True
    assert source.run()["counts"]["changed"] == 1
    assert "Hotel 1" not in source.cards()


def test_a_draft_without_cards_does_not_hold_its_file(prices: Source) -> None:
    """The last card is taken out: the file counts as not read and is read again."""
    prices.publishes = False
    prices.rows = prices.rows[:1]
    saved = prices.load("march")
    session, storage = prices.world.session, prices.world.storage
    [row] = storage.draft_cards(saved["draft_id"])
    done = remove_from_draft(session, ADMIN, prices.base, saved["draft_id"], row["card_id"])
    assert done["status"] == "discarded"

    files = {"f": [{"path": "prices.xlsx", "body": "march"}]}
    again = prices.step("compare", files, records="state.f", **FILE)["result"]
    assert again["counts"]["new"] == 1


def test_a_finished_draft_keeps_no_list_of_its_records(source: Source) -> None:
    published = source.run()["draft_id"]
    source.publishes = False
    source.rows[0] = hotel(1, price_eur=5)
    discarded = source.run()["draft_id"]
    discard_draft(source.world.session, ADMIN, source.base, discarded)
    drafts = source.world.storage.t["drafts"]
    assert drafts[published]["sync_jsonb"] == drafts[discarded]["sync_jsonb"] == {}


def test_a_list_that_replaces_a_file_that_is_gone_continues_its_cards(source: Source) -> None:
    """Each file is a set of its own: January goes, and February has the same codes."""
    folder: list[dict] = [{"path": "january.xlsx"}]
    source.save["card"] = {**source.save["card"], "card_key": "id"}

    def load(price: int, rows: list[int]) -> dict:
        read = source.step("compare", {"f": folder}, records="state.f", **FILE)["result"]
        [item] = read["to_write"]
        source.rows = [hotel(number, price_eur=price) for number in rows]
        changes = source.step(
            "compare",
            {"rows": {"rows": source.rows}},
            records="state.rows",
            **{**source.compare, "sync_set": f"prices in {item['key']}"},
        )["result"]
        saved = source.step(
            "save_draft",
            {"file": item, "changes": changes, "texts": source.describe(changes)},
            comparison="state.changes",
            texts="state.texts",
            completes="state.file",
            **source.save,
        )
        if not saved["ok"]:
            return saved
        return source.step("publish", {"s": saved["result"]}, draft="state.s")

    done = load(10, [1, 2, 3])
    assert done["ok"], done
    first = source.card_id("Hotel 1")

    # Both files are there and say different things: a person has to decide.
    folder.append({"path": "february.xlsx"})
    refused = load(20, [1, 2])
    assert refused["errors"][0]["code"] == "knowledge_card_of_another_source"

    del folder[0]
    done = load(20, [1, 2])
    assert done["ok"], done
    assert source.card_id("Hotel 1") == first
    prices = {
        title: get_card(source.world.session, ADMIN, source.base, row["card_id"])["fields"]["price"]
        for title, row in source.cards().items()
    }
    # A file that left the folder unpublishes nothing: what February does not name stays.
    assert prices == {"Hotel 1": 20, "Hotel 2": 20, "Hotel 3": 10}
