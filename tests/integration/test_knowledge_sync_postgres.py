"""A thousand records of another system as cards, on real PostgreSQL: what changed goes to
the model, what is gone leaves the base."""

from __future__ import annotations

from threading import Barrier, Thread
from types import SimpleNamespace

import pytest

from core.application.knowledge_base import postgres, semantic
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.publication import publish_cards, restore
from core.application.knowledge_base.queries import get_card, list_records
from core.application.knowledge_base.removal import erase_card
from core.application.knowledge_base.search import search
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.types import create_type
from core.application.knowledge_base.workflow_access import change_workflow_access
from core.application.orchestration import knowledge_base_step_runtime as runtime
from tests.integration._knowledge_world import clean_revisions, knowledge_database
from tests.integration.test_knowledge_workflows_postgres import _job, project  # noqa: F401
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, person
from tests.unit.knowledge_base.test_sync import COLUMNS, Source, hotel

# The same stories with real tables; ``source`` is the one of this module.
from tests.unit.knowledge_base.test_sync_originals import (  # noqa: F401
    prices,
    test_a_card_withdrawn_while_it_waited_does_not_come_back,
    test_a_file_with_the_same_rows_moves_all_references_and_publishes_nothing,
    test_a_list_that_replaces_a_file_that_is_gone_continues_its_cards,
    test_a_record_that_comes_back_changed_keeps_what_people_added,
    test_an_unchanged_row_names_the_newer_file_without_a_new_revision,
)
from tests.unit.knowledge_base.test_workflow_only import (  # noqa: F401
    test_a_card_kept_by_a_person_goes_with_its_record,
    test_a_draft_that_nobody_touched_keeps_its_texts,
    test_a_file_with_a_row_that_a_person_corrected_is_read_again,
    test_a_waiting_draft_that_a_person_corrected_is_made_again,
    test_the_base_says_when_it_was_checked_also_when_nothing_changed,
    test_what_people_changed_before_comes_back_from_the_source,
    test_who_decides_and_what_it_needs,
)

pytestmark = pytest.mark.integration

ADMIN = person("anna")
OFF = lambda _account, _text: QueryVector(SemanticState.OFF)  # noqa: E731


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


@pytest.fixture
def source(database, project, monkeypatch) -> Source:  # noqa: F811
    job = {
        "id": _job(database, project),
        "account_id": ACCOUNT,
        "project_id": project,
        "selected_workflow": "nightly",
        "meta": {},
    }
    monkeypatch.setattr(runtime, "_store", lambda: SimpleNamespace(get_job=lambda _id: job))
    monkeypatch.setattr(runtime, "record_run_cards", lambda *_args: None)
    monkeypatch.setattr(postgres, "postgres_session", lambda _store: database.session)
    monkeypatch.setattr(semantic, "SemanticIndex", lambda _store: SimpleNamespace(query=OFF))
    database.query(
        "INSERT INTO registry_workflows (workflow_key, display_name, account_id) "
        "VALUES ('nightly', 'Nightly report', %s)",
        (ACCOUNT,),
    )
    values = {"name": "Places to stay", "audience": "all_employees"}
    base = create_base(database.session, ADMIN, values)["id"]
    fields = [
        {"key": "city", "label": "City", "kind": "text"},
        {"key": "price", "label": "Price", "kind": "number"},
        {"key": "pets", "label": "Pets", "kind": "text"},
    ]
    create_type(database.session, ADMIN, base, {"name": "Hotel", "fields": fields})
    change_workflow_access(database.session, ADMIN, base, read=False, update=True)
    yield Source(SimpleNamespace(session=database.session, job=job), base)
    database.query("DELETE FROM knowledge_bases")
    database.query("DELETE FROM jobs")
    database.query("DELETE FROM registry_workflows")


def test_a_thousand_records_then_ten_changes_and_five_deletions(database, source: Source) -> None:
    source.rows = [hotel(number) for number in range(1, 1001)]
    assert source.run()["counts"]["new"] == 1000
    assert len(source.described) == 1000

    source.described.clear()
    for index in range(10):
        source.rows[index] = hotel(index + 1, price_eur=500 + index)
    del source.rows[-5:]
    done = source.run()

    assert source.described == list(range(1, 11))
    assert (done["counts"]["changed"], done["counts"]["unpublished"]) == (10, 5)
    assert source.run()["status"] == "nothing"
    highest = database.query(
        "SELECT (r.fields_jsonb ->> 'price')::numeric FROM knowledge_cards c "
        "JOIN knowledge_card_revisions r ON r.card_id = c.id AND r.revision = c.published_revision "
        "WHERE c.base_id = %s ORDER BY 1 DESC LIMIT 2",
        (source.base,),
    )
    assert [int(price) for (price,) in highest] == [1075, 1074]
    found = search(database.session, ADMIN, "Hotel 998", embed=OFF, base_ids=[source.base])
    assert "Hotel 998" not in [row["title"] for row in found["results"]]
    assert database.query("SELECT count(*) FROM knowledge_sync_records WHERE gone_at IS NOT NULL")[
        0
    ] == (5,)


def test_gone_and_back(database, source: Source) -> None:
    source.run()
    card_id = source.card_id("Hotel 5")
    lost = source.rows.pop(4)
    assert source.run()["counts"]["unpublished"] == 1
    source.rows.append(lost)
    source.described.clear()
    source.run()
    assert (source.card_id("Hotel 5"), source.described) == (card_id, [])

    source.rows.pop()
    source.run()
    restore(database.session, ADMIN, source.base, card_id)
    assert source.run()["status"] == "nothing"
    card = get_card(database.session, ADMIN, source.base, card_id)
    assert card["updated_by"] == {"workflow_id": "nightly", "name": "Nightly report"}

    # An erased card leaves no record behind. As long as the source has it, it comes back.
    erased = source.card_id("Hotel 1")
    erase_card(database.session, ADMIN, source.base, erased)
    source.run()
    assert source.card_id("Hotel 1") != erased


def test_a_text_the_source_took_back_does_not_return_on_the_next_page(
    database, source: Source
) -> None:
    """An open list keeps its moment, but not what was withdrawn since, also when the
    withdrawal is one of many changes of a publication and the record came back."""
    source.run()
    page = list_records(database.session, ADMIN, source.base, limit=1)
    following = lambda: {  # noqa: E731
        card["title"]: card["fields"]["price"]
        for card in list_records(
            database.session, ADMIN, source.base, limit=50, cursor=page["next_cursor"]
        )["cards"]
    }
    before = following()
    assert {"Hotel 5", "Hotel 6"} <= set(before) and len(before) == 9

    lost = source.rows.pop(4)
    source.rows[4] = hotel(6, price_eur=500)
    done = source.run()
    assert (done["counts"]["unpublished"], done["counts"]["changed"]) == (1, 1)
    # An ordinary edit in the same publication does not hide its card.
    without = {title: price for title, price in before.items() if title != "Hotel 5"}
    assert following() == without

    source.rows.append({**lost, "price_eur": 700})
    source.run()
    assert source.cards()["Hotel 5"]["fields"]["price"] == 700
    assert following() == without

    # The cleanup of old versions neither hides the changed card nor brings this one back.
    for price in range(501, 508):
        source.rows[4] = hotel(6, price_eur=price)
        source.run()
    clean_revisions(database, keep=1)
    assert following() == without


def test_a_change_that_was_taken_back_and_one_that_comes_late(database, source: Source) -> None:
    source.run()
    source.publishes = False
    source.compare |= {"full_list": False, "replace_waiting": True, "source_version": "c1"}
    source.compare["as_of"] = "2026-12-22T10:00:00Z"
    source.rows = [hotel(1, price_eur=1), hotel(2, price_eur=2)]
    assert source.run()["counts"]["changed"] == 2

    source.compare["as_of"] = "2026-12-22T09:00:00Z"
    source.rows = [hotel(1, price_eur=9)]
    assert source.run()["status"] == "late"

    source.compare["as_of"] = "2026-12-22T11:00:00Z"
    source.rows = [hotel(1, price_eur=1)]
    counts = source.run()["counts"]
    assert (counts["changed"], counts["unchanged"], counts["unpublished"]) == (1, 0, 0)
    source.rows = []
    assert source.run()["status"] == "nothing"
    assert (
        database.query("SELECT DISTINCT status FROM knowledge_drafts WHERE status = 'open'") == []
    )

    # The discarded draft still says how new it was.
    source.compare["as_of"] = "2026-12-22T10:30:00Z"
    source.rows = [hotel(2, price_eur=2)]
    assert source.run()["status"] == "late"


def test_an_update_without_changes_makes_a_slower_older_one_late(database, source: Source) -> None:
    """B is read before C and saved after it, and C has everything as it is published."""
    source.run()
    source.publishes = False
    whole = {**source.compare, "full_list": False, "replace_waiting": True}
    compared, finished = Barrier(2), Barrier(2)
    answers: list[dict] = []

    def older() -> None:
        b = Source(source.world, source.base)
        b.compare = {**whole, "as_of": "2026-12-22T10:00:00Z", "source_version": "b"}
        b.rows = [hotel(1, price_eur=1)]
        changes = b.compared()["result"]
        compared.wait(timeout=30)
        finished.wait(timeout=30)
        state = {"changes": changes, "texts": b.describe(changes)}
        given = {"comparison": "state.changes", "texts": "state.texts", **b.save}
        answers.extend((changes, b.step("save_draft", state, **given)["result"]))

    slow = Thread(target=older)
    slow.start()
    compared.wait(timeout=30)
    source.compare = {**whole, "as_of": "2026-12-22T11:00:00Z", "source_version": "c"}
    source.rows = []
    assert source.run()["status"] == "nothing"
    finished.wait(timeout=30)
    slow.join(timeout=30)

    changes, saved = answers
    assert (changes["late"], changes["counts"]["changed"]) == (False, 1)
    assert saved["status"] == "late"
    waiting = "SELECT count(*) FROM knowledge_drafts WHERE status IN ('open', 'submitted')"
    assert database.query(waiting) == [(0,)]
    assert source.cards()["Hotel 1"]["fields"]["price"] != 1
    # What remembers the time is no record of the source: a full list finds nothing gone.
    source.rows = [hotel(number) for number in range(1, 11)]
    source.compare = {"sync_set": "hotels", "record_key": "id", "full_list": True}
    counts = source.compared()["result"]["counts"]
    assert (counts["unchanged"], counts["gone"], counts["new"]) == (10, 0, 0)


@pytest.mark.parametrize("first_changed", [True, False])
def test_of_two_states_with_one_time_the_first_saved_stays(
    database, source: Source, first_changed: bool
) -> None:
    """Both were compared before either was saved, in two connections."""
    source.run()
    source.publishes = False
    moment = {"full_list": False, "replace_waiting": True, "as_of": "2026-12-22T10:00:00Z"}
    whole = {**source.compare, **moment}

    def of(version: str, rows: list[dict]) -> tuple[Source, dict]:
        run = Source(source.world, source.base)
        run.compare, run.rows = {**whole, "source_version": version}, rows
        return run, run.compared()["result"]

    def save(run: Source, changes: dict) -> dict:
        state = {"changes": changes, "texts": run.describe(changes)}
        given = {"comparison": "state.changes", "texts": "state.texts", **run.save}
        return run.step("save_draft", state, **given)["result"]

    stored = (
        "SELECT d.id::text, d.status, d.revision, d.sync_jsonb::text, c.card_id::text, "
        "c.fields_jsonb::text FROM knowledge_drafts d "
        "LEFT JOIN knowledge_draft_cards c ON c.draft_id = d.id ORDER BY 1, 5"
    )
    first = of("commit-x", [hotel(1, price_eur=1)] if first_changed else [])
    second = of("commit-y", [hotel(1, price_eur=2), hotel(2, price_eur=2)])
    assert (first[1]["conflict"], second[1]["conflict"]) == (False, False)
    assert save(*first)["status"] == ("saved" if first_changed else "nothing")
    before = database.query(stored)

    refused = save(*second)
    assert (refused["status"], refused["handled_version"]) == ("conflict", "commit-x")
    again = second[0].compared()["result"]
    assert (again["conflict"], again["handled_version"]) == (True, "commit-x")
    assert database.query(stored) == before
    # The state that was handled may come again.
    assert first[0].compared()["result"]["conflict"] is False
    assert database.query(stored) == before


@pytest.mark.parametrize("published", [False, True])
@pytest.mark.parametrize("between", ["", "newer", "same time"])
def test_a_state_seen_again_later_makes_one_in_between_late(
    database, source: Source, published: bool, between: str
) -> None:
    """A at 10, A again at 12, B at 11. The second A writes nothing, only its time moves."""
    source.run()
    source.publishes = published
    changes = {**source.compare, "full_list": False}

    def run(version: str, hour: int, rows: list[dict], **more: object) -> Source:
        one = Source(source.world, source.base)
        time = {"as_of": f"2026-12-22T{hour}:00:00Z", "source_version": version}
        one.compare, one.rows = {**changes, **time, **more}, rows
        one.publishes = published
        return one

    def save(one: Source, compared: dict) -> dict:
        state = {"changes": compared, "texts": one.describe(compared)}
        given = {"comparison": "state.changes", "texts": "state.texts", **one.save}
        return one.step("save_draft", state, **given)["result"]

    stored = (
        "SELECT d.id::text, d.status, d.revision, d.comment, "
        "(d.sync_jsonb - 'as_of' - 'source_version')::text, c.card_id::text, c.fields_jsonb::text "
        "FROM knowledge_drafts d LEFT JOIN knowledge_draft_cards c ON c.draft_id = d.id "
        "ORDER BY 1, 6"
    )
    a_rows, whole = [hotel(1, price_eur=1)], {"replace_waiting": True}
    first = run("commit-a", 10, a_rows, **whole)
    assert first.run()["status"] == ("published" if published else "saved")
    before = database.query(stored)

    again = run("commit-a", 12, a_rows)
    known = again.compared()["result"]
    assert (known["to_write"], known["late"], known["conflict"]) == ([], False, False)
    if between:
        hour = 13 if between == "newer" else 12
        other = run("commit-c", hour, [hotel(2, price_eur=2)], **whole)
        other.publishes = False
        assert save(other, other.compared()["result"])["status"] == "saved"
        before = database.query(stored)
        done = save(again, known)
        expected = "late" if between == "newer" else "conflict"
        assert (done["status"], done["handled_version"]) == (expected, "commit-c")
        assert database.query(stored) == before
        return
    assert save(again, known)["status"] == ("nothing" if published else "saved")
    assert database.query(stored) == before

    late = run("commit-b", 11, [hotel(2, price_eur=2)], **whole)
    assert late.compared()["result"]["late"] is True
    assert save(late, late.compared()["result"])["status"] == "late"
    # Once more with the same time: nothing moves.
    repeated = again.compared()["result"]
    assert (repeated["conflict"], repeated["handled_version"]) == (False, "commit-a")
    save(again, repeated)
    assert again.compared()["result"]["handled_version"] == "commit-a"
    assert database.query(stored) == before


def test_a_broken_source_leaves_one_draft(database, source: Source) -> None:
    source.run()
    kept, source.rows = source.rows, source.rows[:5]
    first, second = source.run(), source.run()
    assert (first["status"], second["draft_id"]) == ("held", first["draft_id"])
    assert len(source.cards()) == 10
    source.rows = kept
    assert source.run()["status"] == "nothing"
    waiting = "SELECT count(*) FROM knowledge_drafts WHERE status IN ('open', 'submitted')"
    assert database.query(waiting) == [(0,)]


def test_a_card_a_person_made_is_updated_and_never_unpublished(database, source: Source) -> None:
    mine = {"card_key": "h-3", "title": "Hotel 3", "description": "My words."}
    publish_cards(database.session, ADMIN, source.base, [mine])
    source.rows = [hotel(number, code=f"h-{number}") for number in range(1, 11)]
    source.save["card"] = {**COLUMNS, "card_key": "code"}
    source.run()
    del source.rows[2]
    source.run()
    assert source.cards()["Hotel 3"]["revision"] == 2
