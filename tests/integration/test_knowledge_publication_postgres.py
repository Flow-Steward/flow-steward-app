"""Knowledge bases on real PostgreSQL: the catalogue, publication, history and erasure."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import psycopg
import pytest

from core.application.knowledge_base import draft_saving, drafts, publication
from core.application.knowledge_base.bases import (
    create_base,
    get_base,
    list_bases,
    list_people,
    transfer_cards,
)
from core.application.knowledge_base.queries import list_records
from core.application.knowledge_base.types import create_type, delete_type
from core.application.knowledge_base.workflow_access import save_settings
from core.application.management.errors import ServiceConflictError, ServiceNotFoundError
from tests.integration._knowledge_world import (
    ROOT,
    clean_revisions,
    clean_revisions_now,
    knowledge_database,
)
from tests.unit.knowledge_base.knowledge_world import (
    OTHER_ACCOUNT,
    USERS,
    erase_base,
    erase_card,
    person,
)

pytestmark = pytest.mark.integration

MIGRATIONS = sorted((ROOT / "db/migrations").glob("*_knowledge_*.sql"))
ADMIN, OPERATOR, VIEWER = (person(name) for name in ("anna", "oleg", "vera"))
STRANGER = person("anna", account=OTHER_ACCOUNT)


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


@pytest.fixture
def base(database):
    raw = {"name": "Services", "language": "en", "audience": "all_employees"}
    yield create_base(database.session, ADMIN, raw)["id"]
    database.query("DELETE FROM knowledge_list_snapshots")


def _publish(database, base: str, **card) -> str:
    card = {"title": "Pets", "description": "Dogs stay free of charge.", **card}
    return publication.publish_cards(database.session, ADMIN, base, [card]).cards[0]["card_id"]


def _revisions(database, card_id: str) -> list[tuple]:
    return database.query(
        "SELECT revision, published_from, published_until FROM knowledge_card_revisions "
        "WHERE card_id = %s ORDER BY revision",
        (card_id,),
    )


def test_migration_can_run_on_the_baseline(database) -> None:
    """A fresh installation already has the tables; the migration changes nothing there."""
    for path in MIGRATIONS:
        text = path.read_text(encoding="utf-8")
        for _ in range(2):
            with psycopg.connect(database.dsn) as conn:
                conn.execute(text)


def test_migration_creates_the_baseline_objects(database) -> None:
    """Dropped and created by the migrations, the tables describe themselves the same. Only
    the place of a later column differs, and nothing depends on it."""
    describe = """
        SELECT table_name, column_name, data_type, is_nullable, column_default
          FROM information_schema.columns WHERE table_name LIKE 'knowledge\\_%%'
         ORDER BY table_name, column_name
    """
    indexes = "SELECT indexdef FROM pg_indexes WHERE tablename LIKE 'knowledge\\_%%' ORDER BY 1"
    constraints = """
        SELECT conrelid::regclass::text, pg_get_constraintdef(oid) FROM pg_constraint
         WHERE conrelid::regclass::text LIKE 'knowledge\\_%%' ORDER BY 1, 2
    """
    with psycopg.connect(database.dsn) as conn:
        read = lambda: [conn.execute(q).fetchall() for q in (describe, indexes, constraints)]  # noqa: E731
        before = read()
        tables = sorted({row[0] for row in before[0]})
        assert len(tables) == 29
        conn.execute(f"DROP TABLE {', '.join(tables)} CASCADE")
        for path in MIGRATIONS:
            if "permissions" not in path.name:
                conn.execute(path.read_text(encoding="utf-8"))
        assert read() == before
        conn.rollback()


def test_bases_are_listed_by_audience_and_account(database, base: str) -> None:
    closed = create_base(database.session, ADMIN, {"name": "Costs"})["id"]
    names = lambda who: {row["id"] for row in list_bases(database.session, who)}  # noqa: E731
    assert {base, closed} <= names(ADMIN)
    assert base in names(VIEWER) and closed not in names(VIEWER) | names(OPERATOR)
    assert names(STRANGER) == set()
    for reader in (VIEWER, STRANGER):
        with pytest.raises(ServiceNotFoundError):
            get_base(database.session, reader, closed)
    save_settings(database.session, ADMIN, closed, {"owner_user_id": USERS["oleg"][0]})
    assert get_base(database.session, ADMIN, closed)["warnings"] == ["owner_cannot_read"]
    assert get_base(database.session, ADMIN, closed)["owner_name"] == "Oleg"


def test_owners_are_people_of_the_account(database) -> None:
    people = {row["username"]: row["role"] for row in list_people(database.session, ADMIN)}
    assert people == {"anna": "admin", "oleg": "operator", "olga": "operator", "vera": "viewer"}
    assert list_people(database.session, STRANGER) == []


def test_publication_moves_every_pointer_and_repeats_safely(database, base: str) -> None:
    status = {"key": "status", "label": "Status", "kind": "text"}
    create_type(database.session, ADMIN, base, {"name": "Service", "fields": [status]})
    draft = draft_saving.save_draft(
        database.session,
        OPERATOR,
        base,
        [
            {"title": "Rooms", "description": "Rooms", "card_key": "rooms"},
            {
                "title": "Pets",
                "description": "Dogs",
                "card_key": "pets",
                "tags": ["dog"],
                "relations": [{"kind": "applies_to", "card_key": "rooms"}],
                "entity_type": "Service",
                "fields": {"status": "seasonal"},
            },
        ],
    )
    done = publication.publish(database.session, ADMIN, base, draft.draft_id, 1)
    assert publication.publish(database.session, ADMIN, base, draft.draft_id, 1) == done
    assert get_base(database.session, VIEWER, base)["card_count"] == 2
    pets = next(card["card_id"] for card in draft.cards if card["card_key"] == "pets")
    assert _revisions(database, pets) == [(1, 1, None)]
    assert database.query(
        "SELECT fields_jsonb, author, published_by FROM knowledge_card_revisions WHERE card_id = %s",
        (pets,),
    ) == [({"status": "seasonal"}, "oleg", "anna")]
    # The operator who wrote the cards looks after them.
    assert (
        transfer_cards(
            database.session,
            ADMIN,
            base,
            from_user_id=USERS["oleg"][0],
            to_user_id=USERS["olga"][0],
        )
        == 2
    )
    again = draft_saving.save_draft(
        database.session,
        OPERATOR,
        base,
        [{"card_key": "pets", "title": "Pets", "description": "Dogs and cats"}],
    )
    view = drafts.get_draft(database.session, OPERATOR, base, again.draft_id)
    assert view["cards"][0]["published"]["relations"][0]["title"] == "Rooms"
    publication.publish(database.session, ADMIN, base, again.draft_id, 1)
    assert _revisions(database, pets) == [(1, 1, 2), (2, 2, None)]


def test_two_publications_at_once_do_not_overwrite_each_other(database, base: str) -> None:
    card_id = _publish(database, base)
    ids = [
        draft_saving.save_draft(
            database.session,
            OPERATOR,
            base,
            [{"card_id": card_id, "title": "Pets", "description": text}],
        ).draft_id
        for text in ("one", "two")
    ]
    start = threading.Barrier(2)

    def attempt(draft_id: str) -> str:
        start.wait(timeout=30)
        try:
            publication.publish(database.session, ADMIN, base, draft_id, 1)
        except ServiceConflictError as error:
            return str(error.payload["code"])
        return "published"

    with ThreadPoolExecutor(2) as pool:
        results = sorted(pool.map(attempt, ids))
    assert results == ["knowledge_card_conflict", "published"]
    assert [row[0] for row in _revisions(database, card_id)] == [1, 2]


def test_a_failed_publication_is_rolled_back_whole(database, base: str) -> None:
    draft = draft_saving.save_draft(
        database.session, OPERATOR, base, [{"title": "Pets", "description": "Dogs"}]
    )

    @contextmanager
    def failing():
        with database.session() as storage:
            storage.audit = lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("audit"))
            yield storage

    with pytest.raises(RuntimeError):
        publication.publish(failing, ADMIN, base, draft.draft_id, 1)
    row = get_base(database.session, ADMIN, base)
    assert row["card_count"] == 0
    assert database.query("SELECT snapshot_seq FROM knowledge_bases WHERE id = %s", (base,)) == [
        (0,)
    ]
    assert publication.publish(database.session, ADMIN, base, draft.draft_id, 1).snapshot_seq == 1


def test_card_retention_counts_revisions_per_card(database, base: str) -> None:
    old = _publish(database, base, title="Old")
    database.query(
        "UPDATE knowledge_card_revisions SET published_at = now() - interval '1 year' "
        "WHERE card_id = %s",
        (old,),
    )
    busy = _publish(database, base, title="Busy", description="1")
    for number in range(2, 8):
        _publish(database, base, card_id=busy, title="Busy", description=str(number))
    clean_revisions(database, keep=5)
    assert [row[0] for row in _revisions(database, old)] == [1]
    assert [row[0] for row in _revisions(database, busy)] == [3, 4, 5, 6, 7]


def _disorder(database) -> list[tuple]:
    """What no reference of the database refuses, and no action may leave behind."""
    return database.query(
        """
        SELECT 'the published revision is not there or has ended', c.id::text
          FROM knowledge_cards c LEFT JOIN knowledge_card_revisions r
            ON r.card_id = c.id AND r.revision = c.published_revision
         WHERE c.published_revision IS NOT NULL
           AND (r.card_id IS NULL OR r.published_until IS NOT NULL)
        UNION ALL
        SELECT 'a revision is valid that the card does not name', r.card_id::text
          FROM knowledge_card_revisions r JOIN knowledge_cards c ON c.id = r.card_id
         WHERE r.published_until IS NULL AND r.published_from IS NOT NULL
           AND r.revision IS DISTINCT FROM c.published_revision
        UNION ALL
        SELECT 'the type is of another base or gone', r.card_id::text
          FROM knowledge_card_revisions r JOIN knowledge_cards c ON c.id = r.card_id
          LEFT JOIN knowledge_types t ON t.id = r.type_id
         WHERE r.type_id IS NOT NULL AND r.revision = COALESCE(c.published_revision, c.last_revision)
           AND t.base_id IS DISTINCT FROM r.base_id
        """
    )


def test_every_action_leaves_revisions_in_order(database, base: str) -> None:
    tour = create_type(database.session, ADMIN, base, {"name": "Tour"})["id"]
    spare = create_type(database.session, ADMIN, base, {"name": "Spare"})["id"]
    card_id = _publish(database, base, entity_type="Spare")
    steps = [
        lambda: _publish(database, base, card_id=card_id, entity_type="Tour", description="2"),
        lambda: publication.unpublish(database.session, ADMIN, base, card_id),
        lambda: publication.restore(database.session, ADMIN, base, card_id, 2),
        lambda: _publish(database, base, card_id=card_id, description="3"),
        # Only an earlier version has this type.
        lambda: delete_type(database.session, ADMIN, base, spare),
        lambda: clean_revisions(database, keep=1),
        lambda: _publish(database, base, card_id=card_id, description="4"),
        lambda: publication.unpublish(database.session, ADMIN, base, card_id),
        lambda: clean_revisions(database, keep=1),
    ]
    for number, step in enumerate(steps):
        step()
        assert _disorder(database) == [], number
    with pytest.raises(ServiceConflictError):
        delete_type(database.session, ADMIN, base, tour)


def test_the_database_refuses_a_revision_of_another_base(database, base: str) -> None:
    raw = {"name": "Other", "language": "en", "audience": "all_employees"}
    other = create_base(database.session, ADMIN, raw)["id"]
    card_id = _publish(database, base)
    for change, refused in (
        (f"base_id = '{other}'", psycopg.errors.ForeignKeyViolation),
        ("published_until = published_from", psycopg.errors.CheckViolation),
        ("published_until = published_from - 1", psycopg.errors.CheckViolation),
    ):
        with pytest.raises(refused):
            database.query(
                f"UPDATE knowledge_card_revisions SET {change} WHERE card_id = %s", (card_id,)
            )


def test_draft_saves_do_not_evict_publications(database, base: str) -> None:
    card_id = _publish(database, base, description="1")
    for number in range(2, 6):
        _publish(database, base, card_id=card_id, description=str(number))
    card = {"card_id": card_id, "title": "Pets", "description": "draft"}
    draft = draft_saving.save_draft(database.session, OPERATOR, base, [card])
    for number in range(9):
        draft = draft_saving.save_draft(
            database.session,
            OPERATOR,
            base,
            [{**card, "description": f"draft {number}"}],
            draft_id=draft.draft_id,
            expected_revision=draft.revision,
        )
    assert draft.revision == 10
    assert clean_revisions(database, keep=5) == 0
    assert [row[0] for row in _revisions(database, card_id)] == [1, 2, 3, 4, 5]


def test_cleanup_keeps_what_an_open_list_still_shows(database, base: str) -> None:
    card_id = _publish(database, base, description="1")
    database.query(
        "INSERT INTO knowledge_list_snapshots (base_id, snapshot_seq, actor, query_hash, expires_at)"
        " VALUES (%s, 1, 'vera', 'x', now() + interval '10 minutes')",
        (base,),
    )
    for number in range(2, 5):
        _publish(database, base, card_id=card_id, description=str(number))
    clean_revisions(database, keep=1)
    # The later ones as well: without them the list would take the card for a withdrawn one.
    assert [row[0] for row in _revisions(database, card_id)] == [1, 2, 3, 4]
    database.query("UPDATE knowledge_list_snapshots SET expires_at = now() - interval '1 hour'")
    clean_revisions(database, keep=1)
    assert [row[0] for row in _revisions(database, card_id)] == [4]


def _later_pages(database, base: str, cursor: str) -> tuple[dict[str, str], int]:
    """What a person sees on the pages after the first, and how many cards there are."""
    shown: list[tuple[str, str]] = []
    while cursor:
        page = list_records(database.session, VIEWER, base, limit=2, cursor=cursor)
        shown += [(card["title"], card["summary"]) for card in page["cards"]]
        cursor = page["next_cursor"]
    assert len(shown) == len(dict(shown)), "no card is there twice"
    return dict(shown), page["total"]


def _many(database, base: str) -> dict[str, str]:
    return {name: _publish(database, base, title=name, description="1") for name in "ABCDEF"}


def _publish_seven(database, base: str, card_id: str, title: str) -> None:
    for number in range(2, 9):
        _publish(database, base, card_id=card_id, title=title, description=str(number))


def test_a_card_published_often_stays_on_the_next_page_after_the_cleanup(
    database, base: str
) -> None:
    ids = _many(database, base)
    first = list_records(database.session, VIEWER, base, limit=2)
    assert [card["title"] for card in first["cards"]] == ["A", "B"]
    _publish_seven(database, base, ids["D"], "D")
    # Withdrawn by a person, once for good and once until its text was corrected.
    publication.unpublish(database.session, ADMIN, base, ids["E"])
    publication.unpublish(database.session, ADMIN, base, ids["F"])
    _publish_seven(database, base, ids["F"], "F")

    clean_revisions(database, keep=1)
    pages, total = _later_pages(database, base, first["next_cursor"])
    assert (pages, total) == ({"C": "1", "D": "1"}, 4)

    # Nobody pages through it any more, so the last ones are kept again.
    database.query("UPDATE knowledge_list_snapshots SET expires_at = now() - interval '1 hour'")
    clean_revisions(database, keep=1)
    assert [row[0] for row in _revisions(database, ids["D"])] == [8]
    with pytest.raises(ServiceConflictError) as expired:
        _later_pages(database, base, first["next_cursor"])
    assert expired.value.payload["code"] == "knowledge_cursor_expired"


def _while_open(database, meanwhile):
    """A session whose page is read, and whose transaction ends only after ``meanwhile``."""

    @contextmanager
    def session():
        with database.session() as storage:
            yield storage
            meanwhile()

    return session


def test_the_cleanup_during_the_first_page_takes_nothing_from_the_next(database, base: str) -> None:
    ids = _many(database, base)

    def meanwhile() -> None:
        _publish_seven(database, base, ids["F"], "F")
        assert database.query("SELECT 1 FROM knowledge_list_snapshots") == []
        clean_revisions_now(database, keep=1)

    @contextmanager
    def session():
        # The page has read the number of the base, and writes its list only after this.
        with database.session() as storage:
            keep = storage.open_snapshot

            def open_snapshot(**values):
                meanwhile()
                return keep(**values)

            storage.open_snapshot = open_snapshot
            yield storage

    first = list_records(session, VIEWER, base, limit=2)
    pages, total = _later_pages(database, base, first["next_cursor"])
    assert (pages, total) == ({"C": "1", "D": "1", "E": "1", "F": "1"}, 6)


def test_the_cleanup_during_the_last_possible_page_takes_nothing(database, base: str) -> None:
    ids = _many(database, base)
    first = list_records(database.session, VIEWER, base, limit=2)
    _publish_seven(database, base, ids["F"], "F")
    database.query("UPDATE knowledge_list_snapshots SET expires_at = now() + interval '1 second'")

    def meanwhile() -> None:
        time.sleep(1.5)
        # Others see the list as expired, because the page that keeps it is not done yet.
        assert database.query("SELECT expires_at < now() FROM knowledge_list_snapshots") == [
            (True,)
        ]
        clean_revisions(database, keep=1)

    second = list_records(
        _while_open(database, meanwhile), VIEWER, base, limit=2, cursor=first["next_cursor"]
    )
    pages, total = _later_pages(database, base, second["next_cursor"])
    assert (pages, total) == ({"E": "1", "F": "1"}, 6)


def _everything(database) -> str:
    tables = [
        row[0]
        for row in database.query(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_name LIKE 'knowledge\\_%%' OR table_name = 'command_audit_log'"
        )
    ]
    return "".join(str(database.query(f"SELECT t::text FROM {table} t")) for table in tables)


def test_erasure_leaves_no_content_and_survives_a_restore(database, base: str) -> None:
    card_id = _publish(database, base, title="Quartz-7731")
    _publish(database, base, title="Other", relations=[{"kind": "related", "card_id": card_id}])
    draft = draft_saving.save_draft(
        database.session, OPERATOR, base, [{"card_id": card_id, "title": "Quartz-7731 draft"}]
    )
    # A line of a file that could not be read, and the words people may misspell.
    lines = [
        {"line": 1, "card_id": card_id, "card_key": "q", "title": "Quartz-7731", "errors": []},
        {"line": 2, "card_id": None, "card_key": "o", "title": "Another", "errors": []},
    ]

    def bring_back(conn) -> None:
        conn.execute(
            "INSERT INTO knowledge_batches (draft_id, problems_jsonb) VALUES (%s, %s) "
            "ON CONFLICT (draft_id) DO UPDATE SET problems_jsonb = EXCLUDED.problems_jsonb",
            (draft.draft_id, psycopg.types.json.Jsonb(lines)),
        )
        conn.execute(
            "INSERT INTO knowledge_words (base_id, word) VALUES (%s, 'quartzite')", (base,)
        )

    with psycopg.connect(database.dsn) as conn:
        bring_back(conn)
    copied = {
        table: database.query(f"SELECT to_jsonb(t) FROM {table} t WHERE {column} = %s", (card_id,))
        for table, column in (("knowledge_cards", "id"), ("knowledge_card_revisions", "card_id"))
    }
    erase_card(database.session, ADMIN, base, card_id)
    left = _everything(database)
    assert "Quartz-7731" not in left and "quartzite" not in left and "Another" in left

    # An older backup brings the rows back; the restore erases them again.
    with psycopg.connect(database.dsn) as conn:
        for table, rows in copied.items():
            for (row,) in rows:
                conn.execute(
                    f"INSERT INTO {table} SELECT * FROM jsonb_populate_record(NULL::{table}, %s)",
                    (psycopg.types.json.Jsonb(row),),
                )
        bring_back(conn)
        assert conn.execute("SELECT 1 FROM knowledge_cards WHERE id = %s", (card_id,)).fetchone()
        conn.execute("CREATE TEMP TABLE erased AS SELECT * FROM knowledge_erasures")
        conn.execute(
            (ROOT / "core/entrypoints/cli/scripts/knowledge_erasures_reapply.sql").read_text(
                encoding="utf-8"
            )
        )
    left = _everything(database)
    assert "Quartz-7731" not in left and "quartzite" not in left and "Another" in left
    assert get_base(database.session, ADMIN, base)["card_count"] == 1


def test_deleting_a_base_erases_its_cards(database, base: str) -> None:
    _publish(database, base, title="Topaz-1")
    draft_saving.save_draft(database.session, OPERATOR, base, [{"title": "Topaz-1 draft"}])
    erase_base(database.session, ADMIN, base)
    assert "Topaz-1" not in _everything(database)
    with pytest.raises(ServiceNotFoundError):
        get_base(database.session, ADMIN, base)
