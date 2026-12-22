"""Links that follow from data, on real PostgreSQL: counted by one query from work that was
done, replaced as a whole, and gone with their cards."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.application.knowledge_base import postgres, semantic
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.computed_relations import (
    confirm_links,
    delete_links,
    kinds_with_computed,
    propose_links,
)
from core.application.knowledge_base.feedback import review
from core.application.knowledge_base.publication import publish_cards, unpublish
from core.application.knowledge_base.queries import get_card, list_records
from core.application.knowledge_base.relation_kinds import create_kind
from core.application.knowledge_base.removal import erase_card
from core.application.knowledge_base.search import search
from core.application.knowledge_base.types import create_type
from core.application.knowledge_base.workflow_access import change_workflow_access
from core.application.orchestration import knowledge_base_step_runtime as runtime
from tests.integration._knowledge_world import knowledge_database
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, person
from tests.unit.knowledge_base.test_computed_relations import OFF, SENT, Workshop, link

pytestmark = pytest.mark.integration

ADMIN, VIEWER = person("anna"), person("vera")

#: The query the skill flow-steward-workflow-authoring teaches: a case is one job, a pair
#: needs five of them, and the strength says how much more often than by chance.
COUNT = """
WITH used AS (SELECT DISTINCT job, item, part FROM work),
     jobs AS (SELECT count(DISTINCT job)::numeric AS n FROM used),
     single AS (SELECT item, count(DISTINCT job)::numeric AS n FROM used GROUP BY item)
SELECT a.item AS board, b.item AS screw, count(*) AS jobs,
       round(count(*) * (SELECT n FROM jobs) / (sa.n * sb.n), 2)::float AS lift
  FROM used a
  JOIN used b ON b.job = a.job AND a.part = 'board' AND b.part = 'screw'
  JOIN single sa ON sa.item = a.item
  JOIN single sb ON sb.item = b.item
 GROUP BY a.item, b.item, sa.n, sb.n
HAVING count(*) >= 5
 ORDER BY board, lift DESC
"""


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


@pytest.fixture
def shop(database, monkeypatch) -> Workshop:
    [(project,)] = database.query("SELECT gen_random_uuid()::text")
    job = {
        "id": "10000000-0000-0000-0000-00000000000a",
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
    yield Workshop(SimpleNamespace(session=database.session))
    database.query("DELETE FROM knowledge_bases")
    database.query("DELETE FROM knowledge_relation_kinds")
    database.query("DELETE FROM registry_workflows")


def rows_of(database, statement: str) -> list[dict]:
    return [
        {"board": board, "screw": screw, "jobs": jobs, "lift": lift}
        for board, screw, jobs, lift in database.query(statement)
    ]


def test_popular_card_is_not_everywhere(database, shop: Workshop) -> None:
    """Screw s9 is in every job. Oak is fixed with s1 and pine with s2, and that comes first;
    a pair that was seen twice is no link at all."""
    database.query("CREATE TABLE work (job int, item text, part text)")
    try:
        for job in range(1, 41):
            board, screw = ("oak", "s1") if job % 2 else ("pine", "s2")
            used = [(board, "board"), (screw, "screw"), ("s9", "screw")]
            used += [("s3", "screw")] if job <= 2 else []
            for item, part in used:
                database.query("INSERT INTO work VALUES (%s, %s, %s)", (job, item, part))
        done = shop.save(rows_of(database, COUNT))
    finally:
        database.query("DROP TABLE work")
    assert done["ok"], done
    assert shop.shown("oak") == [("s1", 20), ("s9", 20)]
    assert shop.shown("pine") == [("s2", 20), ("s9", 20)]


def test_a_set_replaces_the_one_before(database, shop: Workshop) -> None:
    shop.save([link("oak", f"s{n}", lift=n) for n in range(1, 26)])
    card = get_card(database.session, VIEWER, shop.boards, shop.id(shop.boards, "oak"))
    [group] = card["computed_relations"]
    assert (group["total"], group["cards"][0]["title"]) == (20, "Screw s25")
    found = list_records(
        database.session,
        VIEWER,
        shop.screws,
        filters={"entity_type": "Screw", "fields": {"length": "..8"}},
        linked_to=group["linked_to"],
        limit=50,
    )["cards"]
    assert {row["title"] for row in found} == {"Screw s6", "Screw s7", "Screw s8"}
    assert found[0]["computed_link"]["cases"] == 9

    assert not shop.save([])["ok"]
    assert len(shop.shown()) == 10
    shop.save([link("oak", "s2"), link("pine", "s2")])
    assert shop.shown() == [("s2", 9)]
    assert database.query("SELECT count(*) FROM knowledge_computed_sets") == [(1,)]
    revisions = "SELECT max(last_revision), count(*) FROM knowledge_cards"
    assert database.query(revisions) == [(1, 27)]


def test_both_directions_and_two_steps(database, shop: Workshop) -> None:
    shop.save([link("oak", "s2"), link("pine", "s2")])
    screw = get_card(database.session, VIEWER, shop.screws, shop.id(shop.screws, "s2"))
    [group] = screw["computed_relations"]
    assert (group["relation"], group["total"]) == ("Usually fixes", 2)
    # Boards that are fixed with the same screw.
    same = {
        "card_id": shop.id(shop.boards, "oak"),
        "kinds": ["Usually fixed with:out", "Usually fixed with:in"],
        "hops": 2,
    }
    found = list_records(database.session, VIEWER, shop.boards, linked_to=same)
    assert [row["title"] for row in found["cards"]] == ["Board pine"]


def test_links_go_with_their_card_and_their_base(database, shop: Workshop) -> None:
    shop.save([link("oak", "s1"), link("oak", "s2")])
    unpublish(database.session, ADMIN, shop.screws, shop.id(shop.screws, "s1"))
    assert shop.shown() == [("s2", 9)]
    erase_card(database.session, ADMIN, shop.screws, shop.id(shop.screws, "s2"))
    assert shop.shown() == []
    assert database.query("SELECT count(*) FROM knowledge_computed_links") == [(1,)]
    database.query("DELETE FROM knowledge_bases WHERE id = %s", (shop.screws,))
    assert database.query("SELECT count(*) FROM knowledge_computed_sets") == [(0,)]


def test_an_assistants_set_waits_and_is_replaced(database, shop: Workshop) -> None:
    sent = {
        "to_base_id": shop.screws,
        "kind": "Usually fixed with",
        "links": SENT,
        "note": "Jobs of 2026",
    }
    propose_links(database.session, ADMIN, shop.boards, **sent)
    propose_links(database.session, ADMIN, shop.boards, **sent)
    [waiting] = review(database.session, ADMIN)["computed_links"]
    assert waiting["links"] == [
        {"source": "Board oak", "target": "Screw s1", "strength": 2.5, "cases": 7}
    ]
    assert shop.shown() == []
    confirm_links(database.session, ADMIN, waiting["id"])
    assert shop.shown() == [("s1", 7)]

    changed = {**sent, "links": [{**SENT[0], "to": "s2"}]}
    again = propose_links(database.session, ADMIN, shop.boards, **changed)
    assert shop.shown() == [("s1", 7)]
    confirm_links(database.session, ADMIN, again["set_id"])
    assert shop.shown() == [("s2", 7)]
    [known] = kinds_with_computed(database.session, ADMIN)["computed_links"]
    delete_links(database.session, ADMIN, known["id"])
    assert shop.shown() == []


def test_what_is_bought_together_does_not_answer_a_question(database, shop: Workshop) -> None:
    shop.save([link("oak", "s1")])
    found = search(database.session, VIEWER, "Board oak", embed=OFF)["results"]
    assert "Screw s1" not in [row["title"] for row in found]


def test_fifty_thousand_links(database, shop: Workshop) -> None:
    """A large set is one operation, and a card is still read at once."""
    values = {"name": "Large", "audience": "all_employees"}
    base = create_base(database.session, ADMIN, values)["id"]
    create_type(database.session, ADMIN, base, {"name": "Part", "fields": []})
    change_workflow_access(database.session, ADMIN, base, read=False, update=True)
    for start in range(0, 2500, 100):
        cards = [
            {"card_key": f"p{n}", "title": f"Part {n}", "description": "x"}
            for n in range(start, start + 100)
        ]
        publish_cards(database.session, ADMIN, base, cards)
    fits = {"name": "Fits", "reverse_name": "Is fitted by", "meaning": "It fits"}
    create_kind(database.session, ADMIN, fits)
    pairs = [link(f"p{n}", f"p{(n + step) % 2500}") for n in range(2500) for step in range(1, 21)]
    done = shop.save(pairs, bases=[base], kind="Fits")
    assert done["result"]["counts"]["links"] == 50_000
    [plan] = zip(
        *database.query(
            "EXPLAIN SELECT 1 FROM knowledge_computed_links WHERE source_card_id = %s",
            (shop.id(base, "p1"),),
        ),
        strict=True,
    )
    assert "Seq Scan" not in " ".join(plan)
