"""A large file of prepared cards on real PostgreSQL: one draft, one publication."""

from __future__ import annotations

import json
import resource
import sys
import time

import pytest

from core.application.knowledge_base import drafts, imports, publication, uploads, work_list
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.types import create_type
from core.application.management.errors import ServiceConflictError, ServiceNotFoundError
from tests.integration._knowledge_world import knowledge_database
from tests.unit.knowledge_base.knowledge_world import USERS, person

pytestmark = pytest.mark.integration

ADMIN, OPERATOR = person("anna"), person("oleg")
ROWS, WRONG = 10_000, 20
FIELDS = [
    {"label": "Code", "key": "code", "kind": "text", "import_key": True},
    {"label": "Price", "key": "price", "kind": "number"},
    {"label": "Pack", "key": "pack", "kind": "text"},
]


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


@pytest.fixture
def base(database) -> str:
    raw = {"name": "Goods", "language": "en", "audience": "all_employees"}
    base_id = create_base(database.session, ADMIN, raw)["id"]
    create_type(database.session, ADMIN, base_id, {"name": "Product", "fields": FIELDS})
    return base_id


def line(number: int, price: object, **extra) -> dict:
    return {
        "title": f"Product {number}",
        "description": f"Product number {number} of the price list, sold by the pack.",
        "categories": ["Goods"],
        "fields": {"code": f"{number:06d}", "price": price, "pack": "12 pcs"},
        **extra,
    }


def body(lines, **settings) -> bytes:
    first = {"file": {"type": "Product", **settings}}
    return "\n".join(json.dumps(item) for item in (first, *lines)).encode()


def load(database, base, content: bytes, **options) -> dict:
    file = imports.read_file(content)
    return imports.prepare_batch(database.session, OPERATOR, base, file, **options)


def prices(database, base) -> dict[str, float]:
    rows = database.query(
        "SELECT r.fields_jsonb->>'code', (r.fields_jsonb->>'price')::numeric "
        "FROM knowledge_cards c JOIN knowledge_card_revisions r "
        "ON r.card_id = c.id AND r.revision = c.published_revision WHERE c.base_id = %s",
        (base,),
    )
    return {code: float(price) for code, price in rows}


def test_ten_thousand_lines_with_twenty_errors(database, base, capsys) -> None:
    """The acceptance of ADR 0086 §6: time and memory of every step are printed."""
    took: dict[str, float] = {}

    def timed(name, action):
        started = time.perf_counter()
        result = action()
        took[name] = round(time.perf_counter() - started, 1)
        return result

    expected = {f"{number:06d}": round(number * 0.37 + 1, 2) for number in range(ROWS)}
    wrong = set(range(0, ROWS, ROWS // WRONG))
    lines = [
        line(number, "?" if number in wrong else expected[f"{number:06d}"])
        for number in range(ROWS)
    ]
    answer = timed("load", lambda: load(database, base, body(lines)))
    assert answer["cards"]["new"] == ROWS - WRONG and answer["error_count"] == WRONG
    assert {item["line"] for item in answer["errors"]} == {number + 2 for number in wrong}
    draft_id = answer["draft_id"]
    with pytest.raises(ServiceConflictError):
        publication.publish(database.session, ADMIN, base, draft_id, answer["revision"])
    assert prices(database, base) == {}

    fixes = body([line(number, expected[f"{number:06d}"], line=number + 2) for number in wrong])
    asked = {"draft_id": draft_id, "expected_revision": answer["revision"]}
    answer = timed("correct", lambda: load(database, base, fixes, **asked))
    assert answer["error_count"] == 0 and answer["cards"]["new"] == ROWS
    view = timed("open", lambda: drafts.get_draft(database.session, ADMIN, base, draft_id))
    assert view["card_count"] == ROWS and len(view["cards"]) == drafts.DRAFT_PAGE
    done = timed(
        "publish",
        lambda: publication.publish(database.session, ADMIN, base, draft_id, answer["revision"]),
    )
    assert len(done.cards) == ROWS and done.snapshot_seq == 1
    assert prices(database, base) == expected

    again = [line(number, expected[f"{number:06d}"]) for number in range(ROWS)]
    again[5]["fields"]["price"] = 5
    answer = timed("load again", lambda: load(database, base, body(again)))
    assert answer["cards"] == {"new": 0, "changed": 1, "unchanged": ROWS - 1}
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_mb = peak // (1024 * 1024 if sys.platform == "darwin" else 1024)
    with capsys.disabled():
        print(f"\n{ROWS} lines, {WRONG} errors, seconds: {took}; peak memory {peak_mb} MB")
    assert max(took.values()) < 60 and peak_mb < 1500


def test_an_upload_link_works_once_and_only_for_an_active_person(database, base) -> None:
    cards = uploads.Upload(uploads.Purpose.CARDS)

    def token() -> str:
        link = uploads.create_link(database.session, OPERATOR, base, cards)
        return str(link["path"]).removeprefix(uploads.PATH)

    first = token()
    link = uploads.open_link(database.session, first)
    assert link.scope == OPERATOR
    made = uploads.receive(
        database.session, link.scope, None, link.base_id, link.upload, body([line(1, 2)])
    )
    assert made["cards"]["new"] == 1
    with pytest.raises(ServiceNotFoundError):
        uploads.open_link(database.session, first)
    late, closed = token(), token()
    with database.session() as storage:
        storage.cur.execute(
            "UPDATE knowledge_upload_links SET expires_at = now() - INTERVAL '1 second' "
            "WHERE token_hash = %s",
            (uploads._hash(late),),
        )
    with pytest.raises(ServiceNotFoundError):
        uploads.open_link(database.session, late)
    set_active = "UPDATE users SET is_active = %s WHERE id = %s"
    with database.session() as storage:
        storage.cur.execute(set_active, (False, USERS["oleg"][0]))
    try:
        with pytest.raises(ServiceNotFoundError):
            uploads.open_link(database.session, closed)
    finally:
        with database.session() as storage:
            storage.cur.execute(set_active, (True, USERS["oleg"][0]))


def test_what_a_draft_knows_about_its_file_goes_with_it(database, base) -> None:
    answer = load(database, base, body([line(1, 1), line(2, "?")]))
    count = "SELECT count(*) FROM knowledge_batches WHERE draft_id = %s"
    assert database.query(count, (answer["draft_id"],)) == [(1,)]
    drafts.discard_draft(
        database.session, OPERATOR, base, answer["draft_id"], expected_revision=answer["revision"]
    )
    assert database.query(count, (answer["draft_id"],)) == [(0,)]


def test_chosen_cards_of_a_file_are_published_and_the_rest_waits(database, base) -> None:
    first = load(database, base, body([line(1, 1), line(2, 2), line(3, 3)]))
    publication.publish(database.session, ADMIN, base, first["draft_id"], first["revision"])
    old = load(
        database, base, body([line(1, 10), line(2, 20), line(3, 30)], exported_on="2020-01-01")
    )
    draft_id = old["draft_id"]
    view = drafts.get_draft(database.session, ADMIN, base, draft_id)
    assert view["can_publish_part"] and view["batch"]["older_cards"] == 3
    chosen = [card["card_id"] for card in view["cards"] if card["content"]["title"] != "Product 2"]
    part = {"card_ids": chosen}
    with pytest.raises(ServiceConflictError) as refused:
        publication.publish(database.session, ADMIN, base, draft_id, old["revision"], **part)
    assert refused.value.payload["code"] == "knowledge_batch_older"
    assert refused.value.payload["cards"] == 2
    publication.publish(
        database.session, ADMIN, base, draft_id, old["revision"], older_confirmed=True, **part
    )
    assert prices(database, base) == {"000001": 10, "000002": 2, "000003": 30}

    left = drafts.get_draft(database.session, ADMIN, base, draft_id)
    assert [card["content"]["title"] for card in left["cards"]] == ["Product 2"]
    # The file is still known, with its date, for the card that waits.
    assert (left["batch"]["exported_on"], left["batch"]["older_cards"]) == ("2020-01-01", 1)
    done = drafts.remove_from_draft(
        database.session,
        ADMIN,
        base,
        draft_id,
        [left["cards"][0]["card_id"]],
        expected_revision=left["revision"],
    )
    assert done["status"] == "discarded"
    assert drafts.list_drafts(database.session, ADMIN, base) == []


def test_cards_of_a_file_are_in_the_list_of_the_base(database, base) -> None:
    first = load(database, base, body([line(1, 5), line(2, 7), line(3, 1)]))
    publication.publish(database.session, ADMIN, base, first["draft_id"], first["revision"])
    file = body(
        [line(1, 50), line(4, 3), line(5, 6, categories=["Goods / Paint"]), line(6, "?")],
        exported_on="2020-01-01",
    )
    draft_id = load(database, base, file)["draft_id"]

    def listed(who=ADMIN, **more) -> list[tuple[str, str]]:
        page = work_list.list_with_drafts(database.session, who, base, **more)
        assert page["total"] >= len(page["cards"])
        return [(card["title"].removeprefix("Product "), card["state"]) for card in page["cards"]]

    everything = [
        ("1", "changed"),
        ("2", "published"),
        ("3", "published"),
        ("4", "draft"),
        ("5", "draft"),
    ]
    assert listed() == everything
    assert listed(person("vera")) == [(number, "published") for number in ("1", "2", "3")]
    assert listed(state="published") == everything[1:3]
    assert listed(upload=draft_id) == [everything[0], *everything[3:]]
    by_price = {"filters": {"entity_type": "Product"}, "sort": "-f.price"}
    assert [title for title, _state in listed(**by_price)] == ["1", "2", "5", "4", "3"]
    pages = [listed(sort="-updated", limit=2, page=number) for number in (1, 2, 3)]
    assert sorted(row for page in pages for row in page) == everything
    assert {title for title, _state in pages[0]} < {"1", "4", "5"}
    assert listed(filters={"category": "Goods / Paint"}) == [everything[4]]
    dear = {"entity_type": "Product", "fields": {"price": "6..60"}}
    assert [title for title, _state in listed(filters=dear)] == ["1", "2", "5"]
    named = work_list.waiting_cards(database.session, ADMIN, base, filters=dear)["cards"]
    assert [card["title"] for card in named] == ["Product 1", "Product 5"]

    [waiting] = drafts.list_drafts(database.session, ADMIN, base)
    # One line with an error, and a card that was published after the date of the file.
    assert (waiting["whole"], waiting["questions"]) == (False, 2)
    drafts.discard_draft(database.session, ADMIN, base, draft_id, expected_revision=1)
    assert listed() == [(number, "published") for number in ("1", "2", "3")]
