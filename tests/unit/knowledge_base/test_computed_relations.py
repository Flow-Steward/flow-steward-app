"""Links that follow from data: a set is replaced as a whole, stays apart from the links
people wrote, and is seen on the card and in a list, but not in search."""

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
from core.application.knowledge_base.relation_kinds import create_kind, delete_kind
from core.application.knowledge_base.search import search
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.types import create_type
from core.application.knowledge_base.workflow_access import change_workflow_access
from core.application.management.errors import (
    ServiceConflictError,
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceValidationError,
)
from core.application.orchestration import knowledge_base_step_runtime as runtime
from core.application.workflows.workflow_knowledge_step import validate_knowledge_base_config
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, PROJECT, World, person

ADMIN, OPERATOR, VIEWER = person("anna"), person("otto", role="operator"), person("vera")
OFF = lambda _account, _text: QueryVector(SemanticState.OFF)  # noqa: E731
COLUMNS = {"from": "board", "to": "screw", "strength": "lift", "cases": "jobs"}


def link(board: str, screw: str, lift: float = 2.0, jobs: int = 9) -> dict:
    return {"board": board, "screw": screw, "lift": lift, "jobs": jobs}


class Workshop:
    """Boards and screws in two bases, and the workflow that counts what goes together."""

    def __init__(self, world: World, *, screws: int = 25) -> None:
        self.world = world
        self.boards = self._base("Boards", "Board", ["oak", "pine"])
        self.screws = self._base("Screws", "Screw", [f"s{n}" for n in range(1, screws + 1)])
        kind = {"name": "Usually fixed with", "reverse_name": "Usually fixes", "meaning": "By jobs"}
        self.kind = create_kind(world.session, ADMIN, kind)["kind"]

    def _base(self, name: str, type_name: str, keys: list[str]) -> str:
        values = {"name": name, "audience": "all_employees"}
        base = create_base(self.world.session, ADMIN, values)["id"]
        fields = [{"label": "Length", "kind": "number", "filter": True}]
        create_type(self.world.session, ADMIN, base, {"name": type_name, "fields": fields})
        change_workflow_access(self.world.session, ADMIN, base, read=True, update=True)
        cards = [
            {
                "card_key": key,
                "title": f"{type_name} {key}",
                "description": "Workshop stock.",
                "entity_type": type_name,
                "fields": {"length": index},
            }
            for index, key in enumerate(keys, 1)
        ]
        publish_cards(self.world.session, ADMIN, base, cards)
        return base

    def id(self, base: str, key: str) -> str:
        with self.world.session() as storage:
            return str(storage.cards_by_key(base, {key})[key]["id"])

    def save(self, rows, *, kind: str = "Usually fixed with", bases=None, **config) -> dict:
        return runtime.execute_knowledge_base_step(
            {
                "action": "save_links",
                "base_ids": bases or [self.boards, self.screws],
                "links": "state.pairs",
                "link": COLUMNS,
                "link_kind": kind,
                "result_target": "state.done",
                **config,
            },
            {"job_id": "job-1", "pairs": rows},
            step_id="save_links",
            step_execution_id="save_links",
        )

    def shown(self, key: str = "oak", scope=ADMIN) -> list[tuple[str, int]]:
        card = get_card(self.world.session, scope, self.boards, self.id(self.boards, key))
        return [
            (item["title"].removeprefix("Screw "), item["cases"])
            for group in card["computed_relations"]
            for item in group["cards"]
        ]


@pytest.fixture
def shop(monkeypatch) -> Workshop:
    world = World()
    world.job = {
        "id": "job-1",
        "account_id": ACCOUNT,
        "project_id": PROJECT,
        "selected_workflow": "nightly",
        "meta": {},
    }
    monkeypatch.setattr(runtime, "_store", lambda: SimpleNamespace(get_job=lambda _id: world.job))
    monkeypatch.setattr(postgres, "postgres_session", lambda _store: world.session)
    monkeypatch.setattr(semantic, "SemanticIndex", lambda _store: SimpleNamespace(query=OFF))
    return Workshop(world)


def reason(failed: dict) -> str:
    assert not failed["ok"], failed
    return failed["errors"][0]["code"]


def test_a_card_shows_what_the_data_links_to_it_strongest_first(shop: Workshop) -> None:
    saved = shop.save([link("oak", "s1", 1.5, 6), link("oak", "s2", 3.0, 8), link("pine", "s1")])
    assert saved["ok"], saved
    assert saved["result"]["counts"]["links"] == 3
    assert shop.shown() == [("s2", 8), ("s1", 6)]

    other = get_card(shop.world.session, ADMIN, shop.screws, shop.id(shop.screws, "s1"))
    [group] = other["computed_relations"]
    assert (group["relation"], group["total"]) == ("Usually fixes", 2)
    assert group["calculated_at"]
    # Neither a link a person wrote nor a new revision of a card.
    assert other["relations"] == []
    assert other["revision"] == 1


def test_a_set_is_replaced_as_a_whole(shop: Workshop) -> None:
    shop.save([link("oak", "s1"), link("pine", "s2")])
    shop.save([link("oak", "s3")])
    assert (shop.shown("oak"), shop.shown("pine")) == ([("s3", 9)], [])


@pytest.mark.parametrize(
    ("rows", "code"),
    [
        ([], "knowledge_source_empty"),
        ({"rows": [link("oak", "s9")], "truncated": True}, "knowledge_source_incomplete"),
        ({"rows": [link("oak", "s9")], "next_offset": 1}, "knowledge_source_incomplete"),
        ([link("nobody", "s9")], "knowledge_links_unknown"),
        ([link("oak", "s9", jobs=0)], "knowledge_links_invalid"),
        ([link("oak", "s9"), link("oak", "s9")], "knowledge_links_invalid"),
        ([{"board": "oak", "screw": "s9", "jobs": 7}], "knowledge_links_invalid"),
    ],
)
def test_a_broken_source_changes_nothing(shop: Workshop, rows, code: str) -> None:
    shop.save([link("oak", "s1")])
    assert reason(shop.save(rows)) == code
    assert shop.shown() == [("s1", 9)]


def test_an_error_while_saving_keeps_the_old_set(shop: Workshop) -> None:
    shop.save([link("oak", "s1")])
    shop.world.storage.fail_on = "replace_computed_set"
    assert reason(shop.save([link("oak", "s2")])) == "knowledge_step_failed"
    shop.world.storage.fail_on = None
    assert shop.shown() == [("s1", 9)]


def test_parts_of_a_long_list_are_one_set(shop: Workshop) -> None:
    parts = [{"rows": [link("oak", "s1")]}, {"rows": [link("oak", "s2")]}]
    assert shop.save(parts)["result"]["counts"]["links"] == 2
    cut = [parts[0], {**parts[1], "truncated": True}]
    assert reason(shop.save(cut)) == "knowledge_source_incomplete"


def test_unknown_keys_are_counted_and_named(shop: Workshop) -> None:
    result = shop.save([link("oak", "s1"), link("ash", "s1"), link("oak", "s77")])["result"]
    assert (result["counts"]["unknown"], result["unknown_keys"]) == (2, ["ash", "s77"])


def test_weak_links_and_a_card_with_itself_are_left_out(shop: Workshop) -> None:
    rows = [link("oak", "oak", 9), link("oak", "s1", 1.3), link("oak", "s2", 1.1)]
    counts = shop.save(rows, min_strength="1.2")["result"]["counts"]
    assert (counts["links"], counts["weaker"], counts["unknown"]) == (1, 1, 0)
    create_kind(shop.world.session, ADMIN, {"name": "Used together", "meaning": "By jobs"})
    same = {"kind": "Used together", "bases": [shop.boards]}
    assert reason(shop.save([link("oak", "oak", 9)], **same)) == "knowledge_source_empty"
    counts = shop.save([link("oak", "oak", 9), link("oak", "pine")], **same)["result"]["counts"]
    assert (counts["links"], counts["unknown"]) == (1, 0)
    assert reason(shop.save(rows, min_strength=2)) == "knowledge_source_empty"
    assert shop.save(rows, min_strength="much")["errors"]
    assert ("s1", 9) in shop.shown()


def test_a_card_keeps_its_twenty_strongest_links(shop: Workshop) -> None:
    rows = [link("oak", f"s{n}", lift=n) for n in range(1, 26)]
    assert shop.save(rows)["result"]["counts"] == {
        "links": 20,
        "cards": 1,
        "unknown": 0,
        "wrong_type": 0,
        "weaker": 5,
    }
    card = get_card(shop.world.session, ADMIN, shop.boards, shop.id(shop.boards, "oak"))
    [group] = card["computed_relations"]
    assert (group["total"], len(group["cards"])) == (20, 10)
    listed = list_records(
        shop.world.session, ADMIN, shop.screws, linked_to=group["linked_to"], limit=50
    )
    assert listed["total"] == 20


def test_a_list_joins_the_link_with_a_type(shop: Workshop) -> None:
    shop.save([link("oak", f"s{n}", lift=n) for n in (8, 12)])
    found = list_records(
        shop.world.session,
        VIEWER,
        shop.screws,
        filters={"entity_type": "Screw"},
        linked_to={"card_id": shop.id(shop.boards, "oak"), "kinds": ["Usually fixed with"]},
    )["cards"]
    assert [card["title"] for card in found] == ["Screw s12", "Screw s8"]
    assert [card["computed_link"]["cases"] for card in found] == [9, 9]


def test_links_people_wrote_stay_as_they_are(shop: Workshop) -> None:
    oak, s1 = shop.id(shop.boards, "oak"), shop.id(shop.screws, "s1")
    mine = {
        "title": "Board oak",
        "description": "Mine.",
        "relations": [{"kind": shop.kind, "card_id": s1}],
    }
    publish_cards(shop.world.session, ADMIN, shop.boards, [{**mine, "card_id": oak}])
    shop.save([link("oak", "s2")])
    card = get_card(shop.world.session, ADMIN, shop.boards, oak)
    assert [item["title"] for item in card["relations"]] == ["Screw s1"]
    assert shop.shown() == [("s2", 9)]


def test_search_is_not_led_by_counted_links(shop: Workshop) -> None:
    before = search(shop.world.session, VIEWER, "oak", embed=OFF)["results"]
    shop.save([link("oak", "s1")])
    after = search(shop.world.session, VIEWER, "oak", embed=OFF)["results"]
    assert [hit["title"] for hit in after] == [hit["title"] for hit in before]


def test_a_kind_connects_only_its_types(shop: Workshop) -> None:
    types = {row["name"]: row["id"] for row in shop.world.storage.types(shop.screws)}
    kind = {"name": "Goes with", "meaning": "By jobs", "from_types": [types["Screw"]]}
    create_kind(shop.world.session, ADMIN, kind)
    refused = shop.save([link("oak", "s1")], kind="Goes with")
    assert reason(refused) == "knowledge_links_unknown"


def test_a_kind_without_a_second_name_reads_the_same_from_both(shop: Workshop) -> None:
    rows = [link("s1", "s2", 1.0, 5), link("s2", "s1", 2.0, 5)]
    assert shop.save(rows, kind="related", bases=[shop.screws])["result"]["counts"]["links"] == 1
    for key, other in (("s1", "s2"), ("s2", "s1")):
        card = get_card(shop.world.session, ADMIN, shop.screws, shop.id(shop.screws, key))
        [group] = card["computed_relations"]
        assert [item["title"] for item in group["cards"]] == [f"Screw {other}"]


def test_what_a_run_may_do_decides(shop: Workshop) -> None:
    session = shop.world.session
    change_workflow_access(session, ADMIN, shop.screws, read=True, update=False)
    assert shop.save([link("oak", "s1")])["ok"]
    change_workflow_access(session, ADMIN, shop.screws, read=False, update=True)
    assert shop.save([link("oak", "s1")])["ok"]
    change_workflow_access(session, ADMIN, shop.screws, read=False, update=False)
    assert reason(shop.save([link("oak", "s2")])) == "knowledge_workflow_update_off"
    change_workflow_access(session, ADMIN, shop.screws, read=True, update=False)
    change_workflow_access(session, ADMIN, shop.boards, read=True, update=False)
    assert reason(shop.save([link("oak", "s2")])) == "knowledge_workflow_update_off"
    assert shop.shown() == [("s1", 9)]


def test_a_test_run_writes_nothing(shop: Workshop) -> None:
    shop.world.job["meta"] = {"workflow_test_run": True}
    done = shop.save([link("oak", "s1")])
    assert done["result"]["test_run"] is True
    assert runtime.step_summary(done) == "Would save 1 link for 1 card"
    assert shop.shown() == []


def test_a_withdrawn_card_is_not_shown(shop: Workshop) -> None:
    shop.save([link("oak", "s1"), link("oak", "s2")])
    unpublish(shop.world.session, ADMIN, shop.screws, shop.id(shop.screws, "s1"))
    assert shop.shown() == [("s2", 9)]


def test_a_closed_base_is_not_hinted_at(shop: Workshop) -> None:
    shop.save([link("oak", "s1")])
    shop.world.storage.t["bases"][shop.screws]["audience"] = "administrators"
    assert shop.shown(scope=VIEWER) == []
    assert shop.shown(scope=ADMIN) == [("s1", 9)]


SENT = [{"from": "oak", "to": "s1", "strength": 2.5, "cases": 7}]


def test_what_an_assistant_counted_waits_for_an_administrator(shop: Workshop) -> None:
    session = shop.world.session
    sent = propose_links(
        session,
        OPERATOR,
        shop.boards,
        to_base_id=shop.screws,
        kind="Usually fixed with",
        links=SENT,
        note="Jobs of 2026 from jobs.xlsx",
    )
    assert (sent["status"], shop.shown()) == ("waiting", [])
    [waiting] = review(session, ADMIN)["computed_links"]
    assert waiting["links"][0] == {
        "source": "Board oak",
        "target": "Screw s1",
        "strength": 2.5,
        "cases": 7,
    }
    with pytest.raises(ServiceForbiddenError):
        confirm_links(session, OPERATOR, sent["set_id"])
    confirm_links(session, ADMIN, sent["set_id"])
    assert shop.shown() == [("s1", 7)]
    assert review(session, ADMIN)["computed_links"] == []
    # The set of the workflow stands beside it, and neither replaces the other.
    shop.save([link("oak", "s2")])
    assert sorted(shop.shown()) == [("s1", 7), ("s2", 9)]


def test_an_assistant_says_what_it_counted(shop: Workshop) -> None:
    with pytest.raises(ServiceValidationError):
        propose_links(
            shop.world.session, OPERATOR, shop.boards, kind="related", links=SENT, note=" "
        )


def test_an_administrator_takes_a_set_away(shop: Workshop) -> None:
    session = shop.world.session
    shop.save([link("oak", "s1")])
    with pytest.raises(ServiceConflictError):
        delete_kind(session, ADMIN, shop.kind)
    [found] = kinds_with_computed(session, ADMIN)["computed_links"]
    assert (found["workflow_name"], found["counts"]["links"]) == ("Nightly report", 1)
    assert "computed_links" not in kinds_with_computed(session, VIEWER)
    with pytest.raises(ServiceForbiddenError):
        delete_links(session, OPERATOR, found["id"])
    delete_links(session, ADMIN, found["id"])
    assert shop.shown() == []
    with pytest.raises(ServiceNotFoundError):
        delete_links(session, ADMIN, found["id"])
    delete_kind(session, ADMIN, shop.kind)


def test_the_editor_says_what_is_missing() -> None:
    issues = validate_knowledge_base_config(
        {"action": "save_links", "result_target": "state.done"}, path_prefix="step"
    )
    assert {issue["path"] for issue in issues} == {
        "step.links",
        "step.link_kind",
        "step.link.from",
        "step.link.to",
        "step.link.strength",
        "step.link.cases",
    }
