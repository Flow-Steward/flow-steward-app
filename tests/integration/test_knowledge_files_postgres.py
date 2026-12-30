"""Original files on real PostgreSQL: how long a version lives and what is left behind."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import psycopg
import pytest

from core.application.extensions.artifact_dataset_plane_v2 import ArtifactDatasetPlane
from core.application.extensions.artifact_storage import create_storage_adapter
from core.application.knowledge_base import files, removal
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.draft_saving import save_draft
from core.application.knowledge_base.publication import publish_cards
from core.application.knowledge_base.queries import card_history, get_card
from core.application.management.errors import ServiceError
from core.application.tooling.ops import retention_knowledge
from tests.integration._knowledge_world import ROOT, knowledge_database
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, erase_base, erase_card, person

pytestmark = pytest.mark.integration

ADMIN, OPERATOR, VIEWER = (person(name) for name in ("anna", "oleg", "vera"))


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


@pytest.fixture
def plane():
    return ArtifactDatasetPlane(storage=create_storage_adapter({"backend": "memory"}))


@pytest.fixture
def base(database):
    raw = {"name": "Paints", "language": "en", "audience": "all_employees"}
    yield create_base(database.session, ADMIN, raw)["id"]
    database.query("DELETE FROM knowledge_bases")
    database.query("DELETE FROM knowledge_file_objects")


def _add(database, plane, base, body: bytes = b"%PDF-1.4 one", scope=ADMIN, **more) -> dict:
    values = {"name": "prices.pdf", "content_type": "application/pdf", "body": body, **more}
    return files.add_file(database.session, plane, scope, base, files.NewFile(**values))


def _card(file_id: str, key: str = "enamel", **more) -> dict:
    place = {name: more.pop(name) for name in ("version", "row", "page") if name in more}
    return {
        "card_key": key,
        "title": key.title(),
        "description": "For metal.",
        "sources": [{"file_id": file_id, **place}],
        **more,
    }


def _clean(database, plane, *, keep: int = 5, dry_run: bool = False) -> tuple[int, tuple[int, int]]:
    """One pass of the cleanup, as the nightly job does it, some time after the last change."""
    database.query("UPDATE knowledge_publications SET created_at = now() - interval '1 hour'")
    with psycopg.connect(database.dsn) as conn:
        with conn.cursor() as cur:
            retention_knowledge.delete_or_count_knowledge_revisions(
                cur, cache={}, account_id=ACCOUNT, keep=keep, dry_run=dry_run
            )
            removed = retention_knowledge.delete_or_count_knowledge_files(
                cur, cache={}, dry_run=dry_run
            )
        conn.commit()
        if dry_run:
            return removed, (0, 0)
        return removed, retention_knowledge.remove_orphaned_knowledge_objects(conn, plane)


def _versions(database) -> list[int]:
    rows = database.query("SELECT version FROM knowledge_file_versions ORDER BY version")
    return [row[0] for row in rows]


def _objects(database) -> list[str]:
    return [row[0] for row in database.query("SELECT artifact_id FROM knowledge_file_objects")]


def test_many_cards_share_one_stored_file(database, plane, base) -> None:
    file_id = _add(database, plane, base, name="prices.csv", content_type="text/csv")["file_id"]
    rows = [_card(file_id, f"p-{number}", row=number) for number in range(2, 1002)]
    draft = save_draft(database.session, ADMIN, base, rows, most=1000)
    assert len(draft.cards) == 1000
    assert len(_objects(database)) == 1
    places = database.query(
        "SELECT count(DISTINCT content_jsonb->'sources'->0->>'row') FROM knowledge_draft_cards"
    )
    assert places == [(1000,)]
    assert _clean(database, plane) == (0, (0, 0))


def test_file_version_is_removed_with_last_revision(database, plane, base) -> None:
    file_id = _add(database, plane, base)["file_id"]
    done = publish_cards(database.session, ADMIN, base, [_card(file_id)])
    card_id = done.cards[0]["card_id"]
    _add(database, plane, base, b"%PDF-1.4 two", file_id=file_id)
    for number in (2, 3):
        changed = _card(file_id, card_id=card_id, base_revision=number - 1)
        publish_cards(database.session, ADMIN, base, [{**changed, "description": str(number)}])

    assert _clean(database, plane, keep=3)[0] == 0
    history = card_history(database.session, ADMIN, base, card_id)["revisions"]
    assert [row["content"]["sources"][0]["version"] for row in history] == [2, 2, 1]
    first = files.open_file(database.session, ADMIN, base, file_id, 1).artifact_id

    # The last kept revision that was made from version 1 goes, and the version with it.
    assert _clean(database, plane, keep=2, dry_run=True)[0] == 0
    assert _clean(database, plane, keep=2) == (1, (1, 0))
    assert _versions(database) == [2]
    assert plane.artifact_is_absent(first)
    [source] = get_card(database.session, VIEWER, base, card_id)["sources"]
    assert (source["version"], source.get("removed", False)) == (2, False)


def test_a_draft_keeps_a_version_and_the_newest_stays(database, plane, base) -> None:
    file_id = _add(database, plane, base)["file_id"]
    save_draft(database.session, ADMIN, base, [_card(file_id, version=1)])
    _add(database, plane, base, b"%PDF-1.4 two", file_id=file_id)
    database.query("UPDATE knowledge_file_versions SET added_at = now() - interval '1 year'")
    assert _clean(database, plane)[0] == 0
    assert _versions(database) == [1, 2]


def test_a_file_no_card_used_waits_for_its_days(database, plane, base) -> None:
    _add(database, plane, base)
    assert _clean(database, plane) == (0, (0, 0))
    database.query("UPDATE knowledge_file_versions SET added_at = now() - interval '31 days'")
    assert _clean(database, plane) == (1, (1, 0))
    assert (_objects(database), database.query("SELECT 1 FROM knowledge_files")) == ([], [])


def test_interrupted_upload_and_failed_delete_leave_no_file(database, plane, base) -> None:
    class Lost:
        """Stores the object and fails before the answer; then refuses to delete it."""

        broken = True

        def create_artifact(self, **values):
            plane.create_artifact(**values)
            raise OSError("connection lost")

        def delete_artifact(self, artifact_id):
            if self.broken:
                raise OSError("storage is down")
            return plane.delete_artifact(artifact_id)

        def artifact_is_absent(self, artifact_id):
            return plane.artifact_is_absent(artifact_id)

    lost = Lost()
    with pytest.raises(ServiceError):
        _add(database, lost, base)
    [artifact_id] = _objects(database)
    assert _versions(database) == []
    assert _clean(database, lost) == (0, (0, 1))
    assert _objects(database) == [artifact_id]
    lost.broken = False
    assert _clean(database, lost) == (0, (1, 0))
    assert _objects(database) == []
    assert plane.artifact_is_absent(artifact_id)


def test_a_stored_file_keeps_its_content_when_only_the_answer_is_lost(
    database, plane, base
) -> None:
    calls = []

    @contextmanager
    def session():
        calls.append(1)
        with database.session() as storage:
            yield storage
        if len(calls) == 2:
            raise OSError("the connection was lost after the commit")

    new = files.NewFile(name="prices.pdf", content_type="application/pdf", body=b"%PDF-1.4 one")
    with pytest.raises(ServiceError):
        files.add_file(session, plane, ADMIN, base, new)
    assert _versions(database) == [1]
    assert _clean(database, plane) == (0, (0, 0))
    [artifact_id] = _objects(database)
    assert not plane.artifact_is_absent(artifact_id)


def test_nothing_is_left_of_an_erased_card_and_a_deleted_base(database, plane, base) -> None:
    own = _add(database, plane, base)["file_id"]
    shared = _add(database, plane, base, b"%PDF-1.4 list", name="list.pdf")["file_id"]
    both = _card(own, "client")
    both["sources"] = [{"file_id": own}, {"file_id": shared}]
    publish_cards(database.session, ADMIN, base, [both, _card(shared, "other")])
    [(client,)] = database.query("SELECT id::text FROM knowledge_cards WHERE card_key = 'client'")
    erase_card(database.session, ADMIN, base, client, with_files=True)
    assert _clean(database, plane) == (0, (1, 0))
    assert len(_objects(database)) == 1

    erase_base(database.session, ADMIN, base)
    database.query("UPDATE knowledge_file_objects SET created_at = now() - interval '2 hours'")
    _clean(database, plane)
    assert _objects(database) == []


def test_the_cleanup_of_the_trash_takes_the_documents_that_were_asked_for(
    database, plane, base
) -> None:
    ids = [_add(database, plane, base, b"%PDF-1.4 " + n.encode(), name=n)["file_id"] for n in "abc"]
    own, shared, not_asked = ids
    both = {**_card(own, "client"), "sources": [{"file_id": own}, {"file_id": shared}]}
    cards = [both, _card(shared, "other"), _card(not_asked, "third")]
    publish_cards(database.session, ADMIN, base, cards)
    of_key = dict(database.query("SELECT card_key, id::text FROM knowledge_cards"))
    removal.trash_card(database.session, ADMIN, base, of_key["client"], with_files=True)
    removal.trash_card(database.session, ADMIN, base, of_key["third"])
    # Until then all of them stay, for a restore.
    assert _clean(database, plane) == (0, (0, 0))
    database.query(
        "UPDATE knowledge_cards SET deleted_at = now() - interval '31 days' "
        "WHERE deleted_at IS NOT NULL"
    )
    with psycopg.connect(database.dsn) as conn, conn.cursor() as cur:
        erased = retention_knowledge.erase_or_count_trashed_knowledge(
            cur, cache={}, account_id=ACCOUNT, days=30, dry_run=False
        )
    assert erased == 2
    left = {row[0] for row in database.query("SELECT id::text FROM knowledge_files")}
    assert own not in left and shared in left
    recorded = database.query(
        "SELECT file_id::text FROM knowledge_erasures WHERE file_id IS NOT NULL AND base_id = %s",
        (base,),
    )
    assert recorded == [(own,)]


def test_an_erased_original_does_not_come_back_with_a_backup(database, plane, base) -> None:
    with_card = _add(database, plane, base)["file_id"]
    alone = _add(database, plane, base, b"%PDF-1.4 list", name="list.pdf")["file_id"]
    kept = _add(database, plane, base, b"%PDF-1.4 kept", name="kept.pdf")["file_id"]
    publish_cards(database.session, ADMIN, base, [_card(with_card, "client"), _card(kept)])
    tables = ("knowledge_file_objects", "knowledge_files", "knowledge_file_versions")
    backup = {name: database.query(f"SELECT to_jsonb(t) FROM {name} t") for name in tables}
    [(client,)] = database.query("SELECT id::text FROM knowledge_cards WHERE card_key = 'client'")
    erase_card(database.session, ADMIN, base, client, with_files=True)
    files.delete_file(database.session, plane, ADMIN, base, alone)

    with psycopg.connect(database.dsn) as conn:
        for name, rows in backup.items():
            for (row,) in rows:
                conn.execute(
                    f"INSERT INTO {name} SELECT * FROM jsonb_populate_record(NULL::{name}, %s) "
                    "ON CONFLICT DO NOTHING",
                    (psycopg.types.json.Jsonb(row),),
                )
        conn.execute("CREATE TEMP TABLE erased AS SELECT * FROM knowledge_erasures")
        script = ROOT / "core/entrypoints/cli/scripts/knowledge_erasures_reapply.sql"
        conn.execute(script.read_text(encoding="utf-8"))

    assert database.query("SELECT id::text FROM knowledge_files") == [(kept,)]
    # The base itself stays, and the cleanup removes the stored files for good.
    assert database.query("SELECT count(*) FROM knowledge_bases") == [(1,)]
    _clean(database, plane)
    assert len(_objects(database)) == 1


def test_a_new_card_keeps_the_version_it_names(database, plane, base) -> None:
    """The cleanup and a card that names the version meet; the version must not vanish
    under the card, whoever comes first."""
    file_id = _add(database, plane, base)["file_id"]
    database.query("UPDATE knowledge_file_versions SET added_at = now() - interval '31 days'")
    start = threading.Barrier(2)

    def clean():
        start.wait()
        return _clean(database, plane)

    def write():
        start.wait()
        try:
            return save_draft(database.session, ADMIN, base, [_card(file_id)])
        except ServiceError as refused:
            return refused

    with ThreadPoolExecutor(2) as pool:
        cleaned, written = pool.submit(clean), pool.submit(write)
        cleaned.result(), written.result()
    used = database.query("SELECT count(*) FROM knowledge_file_uses")[0][0]
    if isinstance(written.result(), ServiceError):
        assert (used, _versions(database)) == (0, [])
    else:
        assert (used, _versions(database)) == (1, [1])


def test_the_cleanup_and_a_card_take_a_file_in_the_same_order(database, plane, base) -> None:
    """The other way round each holds what the other needs, and the database stops one."""
    file_id = _add(database, plane, base)["file_id"]
    database.query("UPDATE knowledge_file_versions SET added_at = now() - interval '31 days'")
    waits = "SELECT count(*) FROM pg_locks WHERE NOT granted"
    with ThreadPoolExecutor(1) as pool, psycopg.connect(database.dsn) as saving:
        # A card that is being saved: the file first, and its version a moment later.
        saving.execute("SELECT 1 FROM knowledge_files WHERE id = %s FOR KEY SHARE", (file_id,))
        cleaned = pool.submit(_clean, database, plane)
        for _ in range(100):
            if database.query(waits)[0][0]:
                break
            time.sleep(0.05)
        assert database.query(waits)[0][0], "the cleanup waits for the file"
        locked = "SELECT 1 FROM knowledge_file_versions WHERE file_id = %s FOR KEY SHARE"
        assert saving.execute(locked, (file_id,)).fetchall() == [(1,)]
        saving.commit()
        cleaned.result(timeout=30)


def test_files_are_read_by_those_who_read_the_card(database, plane, base) -> None:
    file_id = _add(database, plane, base, admins_only=True)["file_id"]
    card = publish_cards(database.session, ADMIN, base, [_card(file_id, page=3)]).cards[0]
    [source] = get_card(database.session, OPERATOR, base, card["card_id"])["sources"]
    assert (source["title"], source["page"], source["can_open"]) == ("prices.pdf", 3, False)
    with pytest.raises(ServiceError):
        files.create_file_link(database.session, OPERATOR, base, file_id)
    files.set_file_access(database.session, ADMIN, base, file_id, admins_only=False)
    token = files.create_file_link(database.session, OPERATOR, base, file_id)["path"]
    token = token.rsplit("/", 1)[-1]
    assert files.open_file_link(database.session, token).filename == "prices.pdf"
    with pytest.raises(ServiceError):
        files.open_file_link(database.session, token)
    held = files.create_file_link(database.session, OPERATOR, base, file_id)["path"]
    files.set_file_access(database.session, ADMIN, base, file_id, admins_only=True)
    with pytest.raises(ServiceError):
        files.open_file_link(database.session, held.rsplit("/", 1)[-1])
    [listed] = files.list_files(database.session, VIEWER, base)["files"]
    assert listed["card_count"] == 1
    [made] = files.file_cards(database.session, ADMIN, base, file_id)["cards"]
    assert (made["title"], made["version"], made["newer_version"]) == ("Enamel", 1, None)


def test_the_same_content_for_administrators_closes_the_stored_file(database, plane, base) -> None:
    file_id = _add(database, plane, base)["file_id"]
    publish_cards(database.session, ADMIN, base, [_card(file_id)])
    held = files.create_file_link(database.session, OPERATOR, base, file_id)["path"]
    with pytest.raises(ServiceError) as refused:
        _add(database, plane, base, scope=OPERATOR, admins_only=True)
    assert refused.value.payload["code"] == "knowledge_file_close_forbidden"
    again = _add(database, plane, base, admins_only=True)
    assert (again["file_id"], again["closed_now"]) == (file_id, True)
    with pytest.raises(ServiceError):
        files.open_file_link(database.session, held.rsplit("/", 1)[-1])
    [listed] = files.list_files(database.session, VIEWER, base)["files"]
    assert (listed["admins_only"], listed["can_open"]) == (True, False)
    assert _add(database, plane, base, scope=OPERATOR)["admins_only"] is True
