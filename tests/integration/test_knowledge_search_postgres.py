# ruff: noqa: RUF001 -- questions in other alphabets
"""Lists and search on real PostgreSQL. Vectors come from a stand-in, not from OpenAI."""

from __future__ import annotations

import threading
from unittest.mock import patch

import pytest

from core.application.knowledge_base import publication
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.provider_renewal import retry_failed_passages
from core.application.knowledge_base.queries import describe_base, get_card, list_records
from core.application.knowledge_base.search import search
from core.application.knowledge_base.semantic import QueryVector, SemanticState, index_pending
from core.application.knowledge_base.types import create_type
from core.application.knowledge_base.workflow_access import save_settings
from core.application.management.errors import ServiceConflictError, ServiceError
from core.infrastructure.db import knowledge_graph_store, psycopg_runtime
from tests.integration._knowledge_world import knowledge_database
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, OTHER_ACCOUNT, USERS, person
from tests.unit.knowledge_base.stand_in_embeddings import embed as stand_in

pytestmark = pytest.mark.integration

ADMIN, OPERATOR, VIEWER = (person(name) for name in ("anna", "oleg", "vera"))
STRANGER = person("anna", account=OTHER_ACCOUNT)
OFF = lambda _account, _text: QueryVector(SemanticState.OFF)  # noqa: E731


def meaning(_account: str, text: str) -> QueryVector:
    return QueryVector(SemanticState.ON, tuple(stand_in([text])[0]))


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


@pytest.fixture(autouse=True)
def _clean(database):
    yield
    database.query("DELETE FROM knowledge_bases")
    database.query("DELETE FROM knowledge_unanswered")


def _base(database, language="en", audience="all_employees", name="Services", who=ADMIN) -> str:
    raw = {"name": name, "language": language, "audience": audience}
    return create_base(database.session, who, raw)["id"]


def _publish(database, base: str, *cards: dict, who=ADMIN) -> list[str]:
    cards = [{"title": "Card", "description": "Text", **card} for card in cards]
    done = publication.publish_cards(database.session, who, base, cards).cards
    keys = database.query(
        "SELECT card_key, id::text FROM knowledge_cards WHERE base_id = %s", (base,)
    )
    ids = dict(keys)
    return [ids[card["card_key"]] if "card_key" in card else done[0]["card_id"] for card in cards]


def _index(database) -> int:
    return index_pending(database.session, lambda _account: stand_in)


def _found(database, question: str, *, who=VIEWER, embed=OFF, **more) -> list[str]:
    found = search(database.session, who, question, embed=embed, **more)
    assert found["status"] == ("found" if found["results"] else "not_found")
    return [hit["card_id"] for hit in found["results"]]


def _sync_graph(database, account: str = ACCOUNT) -> bool:
    conn = psycopg_runtime.connect(database.dsn)
    try:
        with conn:
            return knowledge_graph_store.sync_account(conn, account)
    finally:
        conn.close()


@pytest.mark.parametrize(
    "language, text, question",
    [
        ("en", "Guided tours of the old town", "tour"),
        ("lt", "Kelionės į Romą su gidu", "ar yra kelionė"),
        ("lt", "Viešbutis priima šunis", "sunis"),
        ("ru", "Экскурсионные туры по городу", "тур"),
        ("pl", "Wycieczka do Krakowa", "wycieczka"),
    ],
)
def test_word_forms(database, language: str, text: str, question: str) -> None:
    [card_id] = _publish(database, _base(database, language), {"description": text})
    assert _found(database, question) == [card_id]


def test_codes_labels_and_a_misspelling(database) -> None:
    base = _base(database)
    contract, other = _publish(
        database,
        base,
        {"card_key": "QZ-7731", "title": "Contract", "tags": ["insurance"]},
        {"card_key": "QZ-7732", "title": "Contract two", "description": "Vilnius accommodation"},
    )
    assert _found(database, "qz-7731") == [contract]
    assert _found(database, "insurance") == [contract]
    assert _found(database, "acommodation") == [other]
    assert _found(database, "zanzibar") == []


def test_small_words_do_not_match_everything(database) -> None:
    base = _base(database, "lt")
    _publish(database, base, {"description": "Ar su tuo galima ir kada, kaip ir kur"})
    assert _found(database, "ar galima su šunimi") == []


def test_finds_by_meaning(database) -> None:
    pets, price = _publish(
        database,
        _base(database, "ru"),
        {"card_key": "pets", "description": "Размещение с животными разрешено"},
        {"card_key": "price", "description": "Стоимость номера"},
    )
    assert _found(database, "можно ли с собакой", embed=meaning) == []
    assert _index(database) == 2
    assert _found(database, "можно ли с собакой", embed=meaning) == [pets]
    assert _found(database, "can I bring a dog", embed=meaning) == [pets]
    assert _found(database, "kiek kainuoja", embed=meaning) == [price]
    # Nothing is near enough, so the answer is honest.
    assert _found(database, "parking", embed=meaning) == []


def test_only_published_text_is_indexed_and_waiting_is_said(database) -> None:
    from core.application.knowledge_base.draft_saving import save_draft

    base = _base(database)
    save_draft(database.session, OPERATOR, base, [{"title": "Draft", "description": "Dogs"}])
    assert _index(database) == 0
    [card_id] = _publish(database, base, {"description": "Dogs"})
    answer = search(database.session, VIEWER, "refund", embed=meaning)
    assert answer["status"] == "not_found"
    assert [warning["code"] for warning in answer["warnings"]] == ["semantic_indexing"]
    assert _index(database) == 1
    assert search(database.session, VIEWER, "refund", embed=meaning)["warnings"] == []
    _publish(database, base, {"card_id": card_id, "description": "Dogs"}, {"title": "Two"})
    assert database.query("SELECT count(*) FROM knowledge_passages WHERE embedding IS NULL") == [
        (1,)
    ]


def test_a_failed_batch_waits_longer_each_time(database) -> None:
    _publish(database, _base(database), {"description": "Dogs"})

    def broken(_texts):
        raise TimeoutError

    for attempt in (1, 2):
        assert index_pending(database.session, lambda _account: broken) == 0
        [(attempts, seconds)] = database.query(
            "SELECT embedding_attempts, extract(epoch FROM embedding_retry_at - now())::int "
            "FROM knowledge_passages"
        )
        assert attempts == attempt and 25 * attempt <= seconds <= 30 * attempt
        assert _index(database) == 0
        database.query("UPDATE knowledge_passages SET embedding_retry_at = now()")
    assert _index(database) == 1


def test_a_provider_that_works_again_is_tried_at_once(database) -> None:
    _publish(database, _base(database), {"description": "Dogs"})

    def broken(_texts):
        raise TimeoutError

    index_pending(database.session, lambda _account: broken)
    assert _index(database) == 0
    with database.session() as storage:
        connection = storage.cur.connection
        other = "00000000-0000-0000-0000-0000000000ff"
        assert retry_failed_passages(connection, account_id=other) == 0
        assert retry_failed_passages(connection, account_id=ACCOUNT) == 1
    assert _index(database) == 1


def test_two_workers_do_not_take_the_same_passage(database) -> None:
    _publish(database, _base(database), {"description": "Dogs"})
    with database.session() as first:
        assert len(first.claim_passages(ACCOUNT, limit=10, seconds=60)) == 1
        with database.session() as second:
            assert second.claim_passages(ACCOUNT, limit=10, seconds=60) == []


def test_indexing_does_not_wait_for_a_card_that_is_being_published(database) -> None:
    """Both change many passages at once: whoever waited while holding some would stop the
    other, and a publication of many cards would fail."""
    first, second = _publish(database, _base(database), {"card_key": "a"}, {"card_key": "b"})
    with database.session() as indexer:
        passages = indexer.claim_passages(ACCOUNT, limit=10, seconds=60)
    assert {row["card_id"] for row in passages} == {first, second}
    vectors = [
        (row["card_id"], row["ordinal"], row["embedding_input_hash"], stand_in(["Dogs"])[0])
        for row in passages
    ]
    with database.session() as publisher:
        publisher.delete_passages([second])
        with database.session() as indexer:
            indexer.cur.execute("SET LOCAL lock_timeout = '3s'")
            indexer.postpone_passages(passages, max_seconds=60)
            assert retry_failed_passages(indexer.cur.connection, account_id=ACCOUNT) == 1
            assert indexer.store_vectors(vectors) == 1
    kept = database.query("SELECT card_id::text, embedding IS NOT NULL FROM knowledge_passages")
    assert kept == [(first, True)]


def test_a_narrow_scope_loses_nothing_to_the_vector_index(database) -> None:
    crowded, small = _base(database, audience="administrators"), _base(database, name="Small")
    _publish(
        database,
        crowded,
        *({"card_key": f"n{n}", "title": f"Dogs {n}", "description": "Dog"} for n in range(100)),
    )
    [wanted] = _publish(database, small, {"description": "Animals, at an extra cost"})
    while _index(database):
        pass
    assert _found(database, "dog", embed=meaning) == [wanted]
    assert _found(database, "dog", who=ADMIN, embed=meaning, base_ids=[small]) == [wanted]


def test_access_is_part_of_every_signal(database) -> None:
    closed = _base(database, audience="administrators")
    _publish(database, closed, {"description": "Dogs and their price"})
    _index(database)
    assert len(_found(database, "dogs", who=ADMIN, embed=meaning)) == 1
    for who in (VIEWER, OPERATOR, STRANGER):
        assert _found(database, "dogs", who=who, embed=meaning) == []
    save_settings(database.session, ADMIN, closed, {"audience": "operators"})
    assert len(_found(database, "dogs", who=OPERATOR, embed=meaning)) == 1
    assert _found(database, "dogs", who=VIEWER, embed=meaning) == []


def test_relations_come_from_the_graph_and_from_rows_without_it(database) -> None:
    base = _base(database)
    trip, deposit, _far = _publish(
        database,
        base,
        {"card_key": "trip", "description": "Weekend in Vilnius"},
        {
            "card_key": "deposit",
            "description": "Thirty percent",
            "relations": [{"kind": "applies_to", "card_key": "trip"}],
        },
        {
            "card_key": "far",
            "description": "Bank details",
            "relations": [{"kind": "part_of", "card_key": "deposit"}],
        },
    )
    assert _found(database, "vilnius") == [trip, deposit]
    assert _sync_graph(database) is True
    with patch.object(knowledge_graph_store, "_links") as read:
        # Asked every few seconds: without a publication the links are not even read.
        assert _sync_graph(database) is False
    read.assert_not_called()
    with database.session() as storage:
        links = [(deposit, trip, "applies_to")]
        assert knowledge_graph_store.links(storage.cur, ACCOUNT, [trip]) == links
        assert storage.links(ACCOUNT, [trip]) == links
        assert storage.links(OTHER_ACCOUNT, [trip]) == []
        # The graph leaves the transaction's search path as it was.
        assert storage.base(ACCOUNT, base) is not None
    assert _found(database, "vilnius") == [trip, deposit]
    publication.unpublish(database.session, ADMIN, base, deposit)
    # The graph is a moment behind; the withdrawn card is not returned.
    assert _found(database, "vilnius") == [trip]
    assert _sync_graph(database) is True
    with database.session() as storage:
        assert knowledge_graph_store.links(storage.cur, ACCOUNT, [trip]) == []


def test_a_closed_neighbour_in_the_graph_stays_hidden(database) -> None:
    opened, closed = _base(database), _base(database, audience="administrators", name="Costs")
    [trip] = _publish(database, opened, {"description": "Weekend in Vilnius"})
    [margin] = _publish(
        database,
        closed,
        {"title": "Margin", "relations": [{"kind": "applies_to", "card_id": trip}]},
    )
    _sync_graph(database)
    assert _found(database, "vilnius", who=ADMIN) == [trip, margin]
    assert _found(database, "vilnius") == [trip]


def test_lists_page_through_equal_sort_values(database) -> None:
    base = _base(database)
    ids = _publish(database, base, *({"card_key": f"k{n}", "title": "Same"} for n in range(7)))
    for sort in ("title", "-title", "updated", "-updated", "review_by"):
        seen, cursor = [], None
        while True:
            page = list_records(database.session, VIEWER, base, sort=sort, limit=3, cursor=cursor)
            seen += [card["card_id"] for card in page["cards"]]
            cursor = page["next_cursor"]
            if cursor is None:
                break
        assert sorted(seen) == sorted(ids) and len(seen) == 7, sort


def test_a_table_opens_any_page_by_its_number(database) -> None:
    base = _base(database)
    ids = _publish(database, base, *({"card_key": f"k{n}", "title": "Same"} for n in range(7)))
    for sort in ("title", "-title", "updated", "-updated", "review_by"):
        pages = [
            list_records(database.session, VIEWER, base, sort=sort, limit=3, page=number)
            for number in (1, 2, 3)
        ]
        assert [len(page["cards"]) for page in pages] == [3, 3, 1], sort
        assert {card["card_id"] for page in pages for card in page["cards"]} == set(ids), sort
        assert {page["total"] for page in pages} == {7}
        assert [page["next_cursor"] for page in pages] == [None, None, None]
    beyond = list_records(database.session, VIEWER, base, limit=3, page=9)
    assert (beyond["total"], beyond["cards"]) == (7, [])
    # Only the pages an assistant continues keep a snapshot.
    assert database.query("SELECT count(*) AS n FROM knowledge_list_snapshots")[0][0] == 0


def test_list_pages_keep_one_moment(database) -> None:
    base = _base(database)
    a, b = _publish(
        database, base, {"card_key": "a", "title": "A"}, {"card_key": "b", "title": "B"}
    )
    page = list_records(database.session, VIEWER, base, limit=1)
    _publish(database, base, {"card_id": b, "title": "Z"}, {"card_key": "c", "title": "C"})
    rest = list_records(database.session, VIEWER, base, limit=5, cursor=page["next_cursor"])
    assert [card["title"] for card in page["cards"] + rest["cards"]] == ["A", "B"]
    assert [card["card_id"] for card in rest["cards"]] == [b]
    fresh = list_records(database.session, VIEWER, base)
    assert [card["title"] for card in fresh["cards"]] == ["A", "C", "Z"]
    database.query("UPDATE knowledge_list_snapshots SET expires_at = now() - interval '1 second'")
    with pytest.raises(ServiceConflictError):
        list_records(database.session, VIEWER, base, limit=5, cursor=page["next_cursor"])
    assert a


def test_a_withdrawn_text_does_not_return_on_the_next_page(database) -> None:
    base = _base(database)
    _publish(database, base, {"card_key": "a", "title": "A"})
    [wrong] = _publish(database, base, {"card_key": "b", "title": "B with a wrong price"})
    page = list_records(database.session, VIEWER, base, limit=1)
    publication.unpublish(database.session, ADMIN, base, wrong)
    _publish(database, base, {"card_id": wrong, "title": "B corrected"})
    rest = list_records(database.session, VIEWER, base, limit=5, cursor=page["next_cursor"])
    assert rest["cards"] == []
    fresh = list_records(database.session, VIEWER, base)
    assert [card["title"] for card in fresh["cards"]] == ["A", "B corrected"]


def test_filters_and_facets(database) -> None:
    base = _base(database)
    create_type(database.session, ADMIN, base, {"name": "Trip"})
    rome, paris = _publish(
        database,
        base,
        {
            "card_key": "rome",
            "title": "Rome 100%",
            "categories": ["Trips / Italy"],
            "tags": ["Sun"],
            "entity_type": "trip",
            "review_by": "2020-01-01",
        },
        {"card_key": "paris", "title": "Paris", "categories": ["Trips"], "review_by": "2999-01-01"},
    )
    listed = lambda **filters: {  # noqa: E731
        c["card_id"] for c in list_records(database.session, ADMIN, base, filters=filters)["cards"]
    }
    assert listed() == {rome, paris}
    assert listed(category="trips") == {rome, paris}
    assert listed(category="Trips / Italy") == {rome}
    assert listed(tag="sun", entity_type="TRIP") == {rome}
    assert listed(text="100%") == {rome}
    assert listed(tag=["sun", "rain"]) == set()
    assert listed(review="due") == {rome}
    assert listed(owner_user_id=USERS["anna"][0]) == {rome, paris}
    assert listed(owner_user_id=USERS["oleg"][0]) == set()
    described = describe_base(database.session, VIEWER, base)
    # Rome counts for the branch above its own too.
    tree = [{"name": "Trips", "cards": 2}, {"name": "Trips / Italy", "cards": 1}]
    assert (described["categories"], described["more_categories"]) == (tree, 0)
    assert (described["tags"], described["more_tags"]) == ([{"name": "Sun", "cards": 1}], 0)
    assert [item["name"] for item in described["types"]] == ["Trip"]


def test_a_closed_read_that_cannot_be_recorded_returns_nothing(database) -> None:
    closed = _base(database, audience="operators")
    [card_id] = _publish(database, closed, {"title": "Margin"})
    get_card(database.session, OPERATOR, closed, card_id)
    [(actor, target, payload)] = database.query(
        "SELECT actor_id, target_jsonb, payload_jsonb FROM command_audit_log "
        "WHERE command_type = 'knowledge.read' AND target_jsonb ->> 'base_id' = %s",
        (closed,),
    )
    assert actor == "oleg" and target["card_ids"] == [card_id]
    assert "Margin" not in repr((target, payload))
    database.query(
        "ALTER TABLE command_audit_log ADD CONSTRAINT refuse "
        "CHECK (command_type <> 'knowledge.read') NOT VALID"
    )
    try:
        with pytest.raises(ServiceError) as refused:
            get_card(database.session, OPERATOR, closed, card_id)
        assert refused.value.status_code == 503
    finally:
        database.query("ALTER TABLE command_audit_log DROP CONSTRAINT refuse")


def test_a_search_during_a_publication_sees_one_version(database) -> None:
    base = _base(database)
    [card_id] = _publish(database, base, {"description": "price 0"})
    stop, wrong, found, failed = threading.Event(), [], [], []

    def read() -> None:
        try:
            while not stop.is_set():
                look()
        except Exception as error:
            failed.append(error)

    def look() -> None:
        hits = search(database.session, VIEWER, "price", embed=OFF)["results"]
        found.append(len(hits))
        for hit in hits:
            if hit["passage"]["text"] != f"price {hit['revision'] - 1}":
                wrong.append(hit)

    reader = threading.Thread(target=read)
    reader.start()
    for number in range(1, 15):
        _publish(database, base, {"card_id": card_id, "description": f"price {number}"})
    stop.set()
    reader.join()
    assert (failed, wrong) == ([], [])
    assert found and set(found) == {1}
