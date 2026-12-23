"""Cards filled from another system: only what changed is written, and only what is really
gone is unpublished."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.application.knowledge_base import postgres, semantic
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.draft_saving import save_draft
from core.application.knowledge_base.drafts import discard_draft, get_draft, review_queue
from core.application.knowledge_base.publication import publish, publish_cards, restore, unpublish
from core.application.knowledge_base.queries import get_card, list_records
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.types import create_type
from core.application.knowledge_base.workflow_access import change_workflow_access
from core.application.orchestration import knowledge_base_step_runtime as runtime
from core.application.orchestration.knowledge_base_step_runtime import step_summary
from core.application.workflows.workflow_knowledge_step import validate_knowledge_base_config
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, PROJECT, World, person

ADMIN = person("anna")
COLUMNS = {"title": "name", "fields": {"city": "town", "price": "price_eur", "pets": "pets"}}


def hotel(number: int, **change) -> dict:
    row = {
        "id": number,
        "name": f"Hotel {number}",
        "town": "Nida",
        "price_eur": 80 + number,
        "pets": "Allowed" if number % 2 else None,
    }
    return {**row, **change}


class Source:
    """A database, the workflow that reads it, and a stand-in for the model that counts."""

    def __init__(self, world: World, base: str) -> None:
        self.world, self.base = world, base
        self.rows = [hotel(number) for number in range(1, 11)]
        self.described: list[int] = []
        self.compare = {"sync_set": "hotels", "record_key": "id", "full_list": True}
        self.save: dict = {"card": COLUMNS, "entity_type": "Hotel"}
        self.publishes = True

    def step(self, action: str, state: dict, **config) -> dict:
        done = runtime.execute_knowledge_base_step(
            {"action": action, "base_ids": [self.base], "result_target": "state.done", **config},
            {"job_id": "job-1", **state},
            step_id=action,
            step_execution_id=action,
        )
        if done["ok"]:
            self.summary = step_summary(done)
        return done

    def compared(self, answer: dict | None = None) -> dict:
        answer = answer if answer is not None else {"rows": self.rows}
        return self.step("compare", {"rows": answer}, records="state.rows", **self.compare)

    def describe(self, changes: dict) -> dict:
        texts = {}
        for item in changes["to_write"]:
            self.described.append(item["record"]["id"])
            texts[item["key"]] = {"description": f"A quiet house in {item['record']['town']}."}
        return texts

    def run(self) -> dict:
        changes = self.compared()
        assert changes["ok"], changes
        state = {"changes": changes["result"], "texts": self.describe(changes["result"])}
        saved = self.step(
            "save_draft", state, comparison="state.changes", texts="state.texts", **self.save
        )
        assert saved["ok"], saved
        if not self.publishes:
            return saved["result"]
        done = self.step("publish", {"saved": saved["result"]}, draft="state.saved")
        assert done["ok"], done
        return done["result"]

    def cards(self) -> dict[str, dict]:
        rows = list_records(self.world.session, ADMIN, self.base, limit=100)["cards"]
        return {row["title"]: row for row in rows}

    def discard(self, draft_id: str) -> None:
        revision = self.revision(draft_id)
        session, base = self.world.session, self.base
        discard_draft(session, ADMIN, base, draft_id, expected_revision=revision)

    def revision(self, draft_id: str) -> int:
        return self.world.storage.t["drafts"][draft_id]["revision"]

    def card_id(self, title: str) -> str:
        return self.cards()[title]["card_id"]


@pytest.fixture
def source(monkeypatch) -> Source:
    world = World()
    job = {
        "id": "job-1",
        "account_id": ACCOUNT,
        "project_id": PROJECT,
        "selected_workflow": "nightly",
        "meta": {},
    }
    world.job = job
    monkeypatch.setattr(runtime, "_store", lambda: SimpleNamespace(get_job=lambda _id: job))
    monkeypatch.setattr(postgres, "postgres_session", lambda _store: world.session)
    off = SimpleNamespace(query=lambda _account, _text: QueryVector(SemanticState.OFF))
    monkeypatch.setattr(semantic, "SemanticIndex", lambda _store: off)
    base = create_base(
        world.session, ADMIN, {"name": "Places to stay", "audience": "all_employees"}
    )["id"]
    fields = [
        {"key": "city", "label": "City", "kind": "text"},
        {"key": "price", "label": "Price", "kind": "number"},
        {"key": "pets", "label": "Pets", "kind": "text"},
    ]
    create_type(world.session, ADMIN, base, {"name": "Hotel", "fields": fields})
    change_workflow_access(world.session, ADMIN, base, read=False, update=True)
    return Source(world, base)


def test_values_are_copied_and_what_the_source_does_not_say_stays_empty(source: Source) -> None:
    done = source.run()
    assert done["counts"]["new"] == 10
    cards = source.cards()
    first = get_card(source.world.session, ADMIN, source.base, cards["Hotel 1"]["card_id"])
    second = get_card(source.world.session, ADMIN, source.base, cards["Hotel 2"]["card_id"])
    assert first["fields"] == {"city": "Nida", "price": 81, "pets": "Allowed"}
    assert first["card_key"] == "hotels-1"
    assert "pets" not in second["fields"]
    assert first["updated_by"] == {"workflow_id": "nightly", "name": "Nightly report"}


def test_unchanged_row_is_not_rewritten(source: Source) -> None:
    source.run()
    published = len(source.world.storage.t["publications"])
    source.described.clear()

    done = source.run()

    assert (done["status"], source.described) == ("nothing", [])
    assert len(source.world.storage.t["publications"]) == published
    assert source.summary == "Nothing to do: the source has not changed"

    source.rows[3] = hotel(4, price_eur=99, pets=None)
    source.rows[0] = hotel(1, pets=None)
    done = source.run()
    assert source.described == [1, 4]
    assert done["counts"]["changed"] == 2
    fields = {
        title: get_card(source.world.session, ADMIN, source.base, row["card_id"])["fields"]
        for title, row in source.cards().items()
    }
    assert fields["Hotel 4"]["price"] == 99
    # What the source has empty now is empty in the card too.
    assert "pets" not in fields["Hotel 1"]


def test_columns_can_fill_a_card_without_any_model(source: Source) -> None:
    source.save = {"card": {**COLUMNS, "card_key": "id", "description": "town"}}
    source.save["entity_type"] = "Hotel"
    changes = source.compared()["result"]
    saved = source.step(
        "save_draft", {"changes": changes}, comparison="state.changes", **source.save
    )
    assert saved["result"]["counts"]["new"] == 10
    assert source.step("publish", {"s": saved["result"]}, draft="state.s")["ok"]
    assert source.cards()["Hotel 7"]["card_id"]


def test_a_missing_record_unpublishes_its_card_and_brings_it_back(source: Source) -> None:
    source.run()
    card_id = source.card_id("Hotel 5")
    lost = source.rows.pop(4)

    done = source.run()
    assert done["counts"]["unpublished"] == 1
    assert "Hotel 5" not in source.cards()
    assert source.world.storage.t["cards"][card_id]["published_revision"] is None
    assert source.run()["status"] == "nothing"

    source.rows.append(lost)
    source.described.clear()
    source.run()
    # The card is the one it was, and no model wrote it again.
    assert source.card_id("Hotel 5") == card_id
    assert source.described == []
    assert source.run()["status"] == "nothing"


def test_only_cards_of_the_same_set_are_unpublished(source: Source) -> None:
    text = {"title": "Check-in", "description": "From 14:00."}
    publish_cards(source.world.session, ADMIN, source.base, [text])
    # A person made this card; the workflow keeps it up to date and never takes it away.
    mine = {"card_key": "hotels-3", "title": "Hotel 3", "description": "My words."}
    publish_cards(source.world.session, ADMIN, source.base, [mine])
    source.run()
    assert source.cards()["Hotel 3"]["revision"] == 2

    source.world.storage.t["workflows"]["other"] = "Weekly import"
    source.world.job["selected_workflow"] = "other"
    source.compare["sync_set"] = "flats"
    source.save["card"] = {**COLUMNS, "card_key": "code"}
    source.rows = [hotel(n, name=f"Flat {n}", code=f"flat-{n}") for n in range(1, 4)]
    assert source.run()["counts"].get("unpublished", 0) == 0

    source.world.job["selected_workflow"] = "nightly"
    source.compare["sync_set"] = "hotels"
    source.save["card"] = COLUMNS
    source.rows = [hotel(number) for number in range(1, 11) if number != 3]
    source.run()
    assert {"Check-in", "Hotel 3", "Flat 1"} <= set(source.cards())


def test_a_card_of_another_workflow_is_not_taken_over(source: Source) -> None:
    source.run()
    source.world.storage.t["workflows"]["other"] = "Weekly import"
    source.world.job["selected_workflow"] = "other"
    changes = source.compared()["result"]
    refused = source.step(
        "save_draft",
        {"changes": changes, "texts": source.describe(changes)},
        comparison="state.changes",
        texts="state.texts",
        **source.save,
    )
    assert refused["errors"][0]["code"] == "knowledge_card_of_another_source"
    assert "Nightly report" in refused["errors"][0]["details"][0]["message"]

    # A workflow that was deleted leaves its cards to the one that replaces it.
    del source.world.storage.t["workflows"]["nightly"]
    source.rows.pop()
    source.run()
    source.rows.pop()
    assert source.run()["counts"]["unpublished"] == 1


@pytest.mark.parametrize(
    "answer, code",
    [
        ({"rows": []}, "knowledge_source_empty"),
        ({"rows": [hotel(1)], "truncated": True}, "knowledge_source_incomplete"),
        ({"rows": [hotel(1)], "next_offset": 1000}, "knowledge_source_incomplete"),
    ],
)
def test_incomplete_source_unpublishes_nothing(source: Source, answer: dict, code: str) -> None:
    source.run()
    stopped = source.compared(answer)
    assert stopped["errors"][0]["code"] == code
    # The same when the step was given only the rows of that answer.
    rows = source.step("compare", {"rows": answer}, records="state.rows.rows", **source.compare)
    assert rows["errors"][0]["code"] == code
    assert len(source.cards()) == 10


def test_a_long_source_is_read_in_parts(source: Source) -> None:
    source.run()
    del source.rows[8]
    seen: list[str] = []
    source.compare["full_list"] = False
    for start in (0, 5):
        page = {"rows": source.rows[start : start + 5], "next_offset": 5 - start, "seen": seen}
        part = source.step(
            "compare", {"p": page}, records="state.p", seen="state.p.seen", **source.compare
        )
        assert part["result"]["counts"]["gone"] == 0
        seen = part["result"]["seen"]
    source.compare["full_list"] = True
    last = source.step(
        "compare", {"p": {"rows": [], "seen": seen}}, records="state.p", seen="state.p.seen",
        **source.compare,
    )  # fmt: skip
    assert last["result"]["gone"] == ["9"]


def test_many_missing_records_wait_for_an_administrator(source: Source) -> None:
    source.run()
    gone, source.rows = source.rows[:3], source.rows[3:]
    done = source.run()
    assert done["status"] == "held"
    assert "waits for an administrator" in source.summary
    assert len(source.cards()) == 10
    [waiting] = review_queue(source.world.session, ADMIN)
    draft = get_draft(source.world.session, ADMIN, source.base, waiting["id"])
    assert draft["held"]
    assert [card["title"] for card in draft["gone"]] == ["Hotel 1", "Hotel 2", "Hotel 3"]

    # The source was only broken: with its records back the draft has nothing to do.
    source.rows = [*gone, *source.rows]
    assert source.run()["status"] == "nothing"
    assert review_queue(source.world.session, ADMIN) == []

    source.rows = source.rows[3:]
    held = source.run()
    publish(
        source.world.session,
        ADMIN,
        source.base,
        held["draft_id"],
        source.revision(held["draft_id"]),
    )
    assert len(source.cards()) == 7
    assert source.run()["status"] == "nothing"


def test_the_first_load_may_wait_and_is_not_written_twice(source: Source) -> None:
    source.publishes = False
    first = source.run()
    source.described.clear()
    source.rows[0] = hotel(1, price_eur=70)
    del source.rows[9]

    second = source.run()

    # One draft that is always up to date, and only the changed record was described again.
    assert second["draft_id"] == first["draft_id"]
    assert source.described == [1]
    [waiting] = review_queue(source.world.session, ADMIN)
    assert waiting["card_count"] == 9
    publish(source.world.session, ADMIN, source.base, waiting["id"], waiting["revision"])
    source.publishes = True
    assert source.run()["status"] == "nothing"

    source.publishes = False
    source.rows[1] = hotel(2, price_eur=1)
    again = source.run()
    source.discard(again["draft_id"])
    source.described.clear()
    source.run()
    assert source.described == [2]


def test_what_people_added_stays_and_a_withdrawn_card_stays_away(source: Source) -> None:
    source.run()
    session = source.world.session
    first, second = source.card_id("Hotel 1"), source.card_id("Hotel 2")
    mine = {
        "card_id": first,
        "title": "Hotel 1",
        "description": "Corrected.",
        "tags": ["sea"],
        "relations": [{"kind": "related", "card_id": second}],
        "base_revision": 1,
    }
    publish_cards(session, ADMIN, source.base, [mine])
    assert source.run()["status"] == "nothing"
    unpublish(session, ADMIN, source.base, second)

    source.rows[0], source.rows[1] = hotel(1, price_eur=1), hotel(2, price_eur=2)
    source.run()

    card = get_card(session, ADMIN, source.base, first)
    assert (card["tags"], card["fields"]["price"]) == (["sea"], 1)
    # The link led to a card that is not published any more.
    assert card["relations"] == []
    assert "Hotel 2" not in source.cards()

    # A card a person brings back is no longer taken away with its record.
    lost = source.card_id("Hotel 7")
    del source.rows[6]
    source.run()
    restore(session, ADMIN, source.base, lost)
    assert source.run()["status"] == "nothing"
    assert "Hotel 7" in source.cards()


def test_a_correction_does_not_stop_the_next_run(source: Source) -> None:
    source.run()
    source.publishes = False
    source.rows[0] = hotel(1, price_eur=5)
    source.run()
    card = {"card_id": source.card_id("Hotel 1"), "title": "Hotel 1", "description": "Corrected."}
    publish_cards(source.world.session, ADMIN, source.base, [{**card, "base_revision": 1}])
    source.publishes = True
    source.rows[1] = hotel(2, price_eur=6)
    assert source.run()["counts"]["changed"] == 2


def test_what_a_person_corrected_in_the_draft_is_not_written_over(source: Source) -> None:
    """Until the draft is published, later runs add to it."""
    source.publishes = False
    draft = source.run()["draft_id"]
    session, storage = source.world.session, source.world.storage

    def waiting() -> dict[str, dict]:
        return {row["card_key"]: row for row in storage.draft_cards(draft)}

    def write(texts: dict) -> dict:
        changes = source.compared()["result"]
        texts = {item["key"]: texts for item in changes["to_write"]}
        state = {"changes": changes, "texts": texts}
        return source.step(
            "save_draft", state, comparison="state.changes", texts="state.texts", **source.save
        )["result"]

    row = waiting()["hotels-1"]
    corrected = {
        "card_id": str(row["card_id"]),
        "title": row["content_jsonb"]["title"],
        "description": "A house by the forest.",
        "fields": {"price": 1},
        "base_revision": 0,
    }
    save_draft(
        session, ADMIN, source.base, [corrected], draft_id=draft, expected_revision=1, via="ui"
    )
    source.rows[0] = hotel(1, price_eur=70)
    source.rows[1] = hotel(2, price_eur=60)
    saved = write({"description": "New words.", "tags": ["quiet"]})
    assert saved["draft_id"] == draft
    assert saved["kept"] == [{"card_key": "hotels-1", "parts": ["description"]}]
    first, second = waiting()["hotels-1"], waiting()["hotels-2"]
    assert first["content_jsonb"]["description"] == "A house by the forest."
    assert first["content_jsonb"]["tags"] == ["quiet"]
    # A value of the source is not a matter of opinion.
    assert first["fields_jsonb"]["price"] == 70
    assert second["content_jsonb"]["description"] == "New words."
    # The correction is remembered for every later run too.
    source.rows[0] = hotel(1, price_eur=71)
    assert write({"description": "Newer words."})["kept"] == saved["kept"]
    assert waiting()["hotels-1"]["content_jsonb"]["description"] == "A house by the forest."


def test_a_record_without_a_text_is_tried_again(source: Source) -> None:
    changes = source.compared()["result"]
    texts = source.describe(changes)
    del texts["4"]
    state = {"changes": changes, "texts": texts}
    saved = source.step(
        "save_draft", state, comparison="state.changes", texts="state.texts", **source.save
    )["result"]
    assert (saved["counts"]["skipped"], saved["skipped"]) == (1, ["4"])
    source.step("publish", {"s": saved}, draft="state.s")
    source.described.clear()
    source.run()
    assert source.described == [4]


def test_a_model_cannot_write_values_of_the_source(source: Source) -> None:
    changes = source.compared()["result"]
    texts = {
        item["key"]: {"description": "x", "fields": {"price": 1}} for item in changes["to_write"]
    }
    refused = source.step(
        "save_draft",
        {"changes": changes, "texts": texts},
        comparison="state.changes",
        texts="state.texts",
        **source.save,
    )
    assert "may have only" in refused["detail"]


def test_a_file_is_settled_with_the_rows_it_had(source: Source) -> None:
    """The folder and the rows of one file are two comparisons and one draft."""
    files = [{"path": "/in/prices.xlsx", "size": 10, "modified": "2027-01-01"}]
    folder = {
        "sync_set": "files",
        "record_key": "path",
        "compare_by": ["size", "modified"],
        "full_list": False,
    }

    def read_folder() -> dict:
        return source.step("compare", {"f": files}, records="state.f", **folder)["result"]

    def read_file(item: dict) -> dict:
        changes = source.compared()["result"]
        texts = source.describe(changes)
        saved = source.step(
            "save_draft",
            {"file": item, "changes": changes, "texts": texts},
            comparison="state.changes",
            texts="state.texts",
            completes="state.file",
            **source.save,
        )
        return source.step("publish", {"s": saved["result"]}, draft="state.s")["result"]

    [item] = read_folder()["to_write"]
    assert read_file(item)["status"] == "published"
    assert read_folder()["to_write"] == []

    # Another date and the same rows: the file is read once and nothing is published.
    files[0]["modified"] = "2027-01-02"
    [item] = read_folder()["to_write"]
    assert read_file(item)["status"] == "nothing"
    assert read_folder()["counts"]["unchanged"] == 1
    # A folder is often cleaned. That says nothing about the cards.
    files.clear()
    assert read_folder()["counts"]["gone"] == 0
    assert len(source.cards()) == 10


def test_a_file_that_is_read_in_parts_counts_as_read_after_the_last_one(source: Source) -> None:
    """A run that stops between two parts would otherwise leave the rest out for ever."""
    folder = {"sync_set": "files", "record_key": "path", "full_list": False}

    def waiting_files() -> list[dict]:
        files = [{"path": "/in/prices.xlsx", "size": 10}]
        return source.step("compare", {"f": files}, records="state.f", **folder)["result"][
            "to_write"
        ]

    def save(rows: list, more: int | None, seen: list) -> list:
        page = {"rows": rows, "next_offset": more}
        changes = source.step(
            "compare", {"p": page, "seen": seen}, records="state.p", seen="state.seen",
            **source.compare,
        )["result"]  # fmt: skip
        [file] = waiting_files()
        done = source.step(
            "save_draft",
            {"file": file, "changes": changes, "texts": source.describe(changes)},
            comparison="state.changes",
            texts="state.texts",
            completes="state.file",
            **source.save,
        )
        assert done["ok"], done
        done = source.step("publish", {"s": done["result"]}, draft="state.s")
        assert done["ok"], done
        return changes["seen"]

    source.compare["full_list"] = False
    seen = save(source.rows[:5], 5, [])
    seen = save(source.rows[5:], None, seen)
    assert len(source.cards()) == 10
    assert len(waiting_files()) == 1
    source.compare["full_list"] = True
    save([], None, seen)
    assert waiting_files() == []


def test_a_file_that_is_still_written_waits_and_a_cut_folder_stops_the_run(
    source: Source,
) -> None:
    done = {"name": "march.xlsx", "size_bytes": 10, "modified_at": "2027-03-01"}
    growing = {"name": "april.xlsx", "size_bytes": 5, "modified_at": "2027-04-01"}
    folder = {
        "sync_set": "files",
        "record_key": "name",
        "compare_by": ["size_bytes", "modified_at"],
        "full_list": False,
        "records": "state.now.files",
        "earlier": "state.before.files",
    }
    state = {
        "before": {"files": [done, growing]},
        "now": {"files": [done, {**growing, "size_bytes": 9}, {**done, "name": "may.xlsx"}]},
    }
    answer = source.step("compare", state, **folder)["result"]
    assert [item["key"] for item in answer["to_write"]] == ["march.xlsx"]
    assert answer["unfinished"] == ["april.xlsx", "may.xlsx"]
    assert "2 still being written" in source.summary
    # The next run finds them quiet.
    state["before"] = state["now"]
    answer = source.step("compare", state, **folder)["result"]
    assert {item["key"] for item in answer["to_write"]} == {"april.xlsx", "march.xlsx", "may.xlsx"}
    # The folder has more files than its list may hold: none is left out silently.
    state["now"]["truncated"] = True
    cut = source.step("compare", state, **folder)
    assert cut["errors"][0]["code"] == "knowledge_source_incomplete"
    assert source.step("compare", state, **{**folder, "records": "state.now"})["ok"] is False
    # A drive gives its list in pages. The first one alone is not the folder.
    state["now"].update(truncated=False, next_cursor="page-2")
    cut = source.step("compare", state, **folder)
    assert cut["errors"][0]["code"] == "knowledge_source_incomplete"
    state["none"] = []
    assert source.step("compare", state, **folder, seen="state.none")["ok"]


def test_a_test_run_writes_nothing(source: Source) -> None:
    source.world.job["meta"] = {"workflow_test_run": True}
    done = source.run()
    assert (done["status"], done["counts"]["new"]) == ("published", 10)
    assert source.world.storage.t["cards"] == {} and source.world.storage.t["drafts"] == {}


@pytest.mark.parametrize(
    "rows, words",
    [
        ([{"id": ""}], "no usable value"),
        ([{"id": 1}, {"id": "1"}], "twice"),
        (["text"], "row with named columns"),
    ],
)
def test_records_need_a_key_of_their_own(source: Source, rows: list, words: str) -> None:
    refused = source.compared({"rows": rows})
    assert words in refused["errors"][0]["details"][0]["message"]


def test_comparing_needs_only_the_switch_for_updating_and_shows_no_card(source: Source) -> None:
    source.run()
    source.rows[0] = hotel(1, price_eur=5)
    answer = source.compared()["result"]
    assert "quiet house" not in str(answer)
    change_workflow_access(source.world.session, ADMIN, source.base, read=True, update=False)
    assert source.compared()["errors"][0]["code"] == "knowledge_workflow_update_off"


@pytest.mark.parametrize(
    "config, field",
    [
        (
            {"action": "compare", "records": "state.r", "sync_set": "a", "record_key": "id"},
            "full_list",
        ),
        (
            {"action": "compare", "records": "state.r", "full_list": True, "record_key": "id"},
            "sync_set",
        ),
        ({"action": "save_draft", "cards": "state.r", "texts": "state.t"}, "texts"),
        ({"action": "save_draft", "cards": "state.r", "comparison": "state.c"}, "cards"),
    ],
)
def test_wrong_settings_are_named(config: dict, field: str) -> None:
    issues = validate_knowledge_base_config({**config, "result_target": "state.x"}, path_prefix="o")
    assert [issue["path"] for issue in issues] == [f"o.{field}"]
