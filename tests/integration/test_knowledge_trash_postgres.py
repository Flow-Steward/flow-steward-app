"""The trash of knowledge on PostgreSQL: its page, its commands and the nightly cleanup."""

from __future__ import annotations

from types import SimpleNamespace

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from core.application.knowledge_base import feedback, publication, queries, removal
from core.application.knowledge_base.bases import create_base, get_base, list_bases
from core.application.knowledge_base.search import search
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.management.command_services import TrashLifecycleService
from core.application.management.errors import ServiceNotFoundError
from core.application.tooling.ops import retention_knowledge
from core.entrypoints.api.trash import create_api_trash_router
from core.infrastructure.db import psycopg_runtime
from tests.integration._knowledge_world import knowledge_database
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, OTHER_ACCOUNT, person

ADMIN, VIEWER = person("anna"), person("vera")
OFF = lambda _account, _text: QueryVector(SemanticState.OFF)  # noqa: E731

database = pytest.fixture(scope="module")(knowledge_database)


@pytest.fixture
def base(database) -> str:
    database.query("DELETE FROM knowledge_bases")
    database.query("DELETE FROM knowledge_erasures")
    new = {"name": "Services", "audience": "all_employees"}
    return create_base(database.session, ADMIN, new)["id"]


@pytest.fixture
def client(database):
    """The page of the trash, with the real service behind it."""
    conn = psycopg_runtime.connect(database.dsn)
    conn.autocommit = True

    def exists(statement: str, *names: str) -> bool:
        return bool(database.query(f"SELECT 1 FROM information_schema.{statement}", names))

    logger = SimpleNamespace(
        conn=conn,
        _table_exists=lambda table: exists("tables WHERE table_name = %s", table),
        _column_exists=lambda table, column: exists(
            "columns WHERE table_name = %s AND column_name = %s", table, column
        ),
    )
    audit = SimpleNamespace(log_action=lambda **_entry: None)
    service = TrashLifecycleService(get_logger=lambda: logger, get_audit_store=lambda: audit)
    app = FastAPI()
    app.include_router(
        create_api_trash_router(
            require_authenticated_user=lambda *_args, **_kwargs: {},
            auth_admin_roles={"admin"},
            get_logger_only=lambda: logger,
            real_dict_cursor_kwargs=lambda: {
                "cursor_factory": psycopg_runtime.extras.RealDictCursor
            },
            request_scope=lambda _request, **_kwargs: ADMIN,
            trash_lifecycle_service=lambda: service,
            service_error_response=lambda error: JSONResponse(
                {"error": str(error)}, error.status_code
            ),
            api_error_response=lambda error: JSONResponse({"error": repr(error)}, 500),
            err_admin_role_required="admin required",
            err_database_not_configured="database unavailable",
        )
    )
    yield TestClient(app)
    conn.close()


def _publish(database, base: str, title: str, **more) -> str:
    card = {"title": title, "description": f"About {title}.", **more}
    return publication.publish_cards(database.session, ADMIN, base, [card]).cards[0]["card_id"]


def _found(database, question: str) -> list[str]:
    return [row["title"] for row in search(database.session, ADMIN, question, embed=OFF)["results"]]


def _trash(client) -> dict[str, tuple[str, str, str]]:
    items = client.get("/api/trash").json()["items"]
    return {
        row["entity_id"]: (row["entity_type"], row["label"], row["deleted_by"])
        for row in items
        if row["entity_type"].startswith("knowledge_")
    }


def _clean(database, *, days: int = 30, dry_run: bool = False) -> int:
    with psycopg.connect(database.dsn) as conn, conn.cursor() as cur:
        return retention_knowledge.erase_or_count_trashed_knowledge(
            cur, cache={}, account_id=ACCOUNT, days=days, dry_run=dry_run
        )


def _age(database, table: str, entity_id: str, days: int = 31) -> None:
    database.query(
        f"UPDATE {table} SET deleted_at = now() - make_interval(days => %s) WHERE id = %s",
        (days, entity_id),
    )


def test_a_card_goes_to_the_trash_and_back(database, base, client) -> None:
    other = _publish(database, base, "Parking")
    links = [{"kind": "related", "card_id": other}]
    card = _publish(database, base, "Breakfast", relations=links)
    feedback.report_card(database.session, VIEWER, base, card, "Wrong price")
    removal.trash_card(database.session, ADMIN, base, card)

    assert _found(database, "Breakfast") == []
    assert queries.list_withdrawn(database.session, ADMIN, base) == []
    assert feedback.review(database.session, ADMIN)["reports"] == []
    with database.session() as storage:
        counts = storage.queue_counts(ACCOUNT, "anna", {"all_employees"}, days=30)
    assert counts["review"] == 0
    with pytest.raises(ServiceNotFoundError):
        queries.get_card(database.session, ADMIN, base, card)
    assert _trash(client) == {card: ("knowledge_card", "Breakfast (Services)", "anna")}

    assert client.post(f"/api/trash/knowledge_card/{card}/restore").status_code == 200
    assert _trash(client) == {}
    assert _found(database, "Breakfast")[0] == "Breakfast"
    again = queries.get_card(database.session, VIEWER, base, card)
    assert [link["card_id"] for link in again["relations"]] == [other]
    # Its texts are both there, and a second restore finds nothing to do.
    assert len(queries.card_history(database.session, ADMIN, base, card)["revisions"]) == 2
    assert client.post(f"/api/trash/knowledge_card/{card}/restore").status_code == 404


def test_a_base_goes_to_the_trash_and_back(database, base, client) -> None:
    card, deleted = (_publish(database, base, title) for title in ("Breakfast", "Parking"))
    removal.trash_card(database.session, ADMIN, base, deleted)
    removal.trash_base(database.session, ADMIN, base)
    assert list_bases(database.session, ADMIN, archived=True) == []
    assert _found(database, "Breakfast") == []
    # The card that was deleted before belongs to the base now.
    assert _trash(client) == {base: ("knowledge_base", "Services", "anna")}

    assert client.post(f"/api/trash/knowledge_base/{base}/restore").status_code == 200
    assert get_base(database.session, VIEWER, base)["card_count"] == 1
    assert queries.get_card(database.session, VIEWER, base, card)["title"] == "Breakfast"
    assert list(_trash(client)) == [deleted]


def test_the_trash_page_deletes_and_erases(database, base, client) -> None:
    card = _publish(database, base, "Quartz-7731")
    # Only what is in the trash is erased.
    assert client.post(f"/api/trash/knowledge_card/{card}/hard-delete").status_code == 404
    removal.trash(database.session, ADMIN, removal.CARD, card)
    assert client.post(f"/api/trash/knowledge_card/{card}/hard-delete").status_code == 200
    assert (
        database.query("SELECT 1 FROM knowledge_card_revisions WHERE card_id = %s", (card,)) == []
    )
    removal.trash_base(database.session, ADMIN, base)
    assert client.post(f"/api/trash/knowledge_base/{base}/hard-delete").status_code == 200
    assert database.query("SELECT 1 FROM knowledge_bases WHERE id = %s", (base,)) == []
    written = "SELECT base_id::text, card_id::text FROM knowledge_erasures ORDER BY card_id"
    assert database.query(written) == [(base, card), (base, None)]


def test_the_cleanup_erases_what_waited_too_long(database, base) -> None:
    old, young, kept = (_publish(database, base, title) for title in ("Quartz", "Topaz", "Opal"))
    for card in (old, young):
        removal.trash_card(database.session, ADMIN, base, card)
    _age(database, "knowledge_cards", old)
    _age(database, "knowledge_cards", young, 29)
    assert _clean(database, dry_run=True) == 1
    assert database.query("SELECT count(*) FROM knowledge_cards") == [(3,)]
    assert _clean(database) == 1
    left = {row[0] for row in database.query("SELECT id::text FROM knowledge_cards")}
    assert left == {young, kept}
    assert database.query("SELECT card_id::text, erased_by FROM knowledge_erasures") == [
        (old, "retention")
    ]
    words = {row[0] for row in database.query("SELECT word FROM knowledge_words")}
    assert "quartz" not in words and "opal" in words
    [(done, who)] = database.query(
        "SELECT command_type, actor_id FROM command_audit_log WHERE target_jsonb ->> 'card_id' = %s "
        "AND actor_type = 'system'",
        (old,),
    )
    assert (done, who) == ("knowledge.card.erase", "retention")

    # A base takes its cards along, also one that was deleted before it.
    removal.trash_base(database.session, ADMIN, base)
    assert _clean(database) == 0
    _age(database, "knowledge_cards", young)
    assert _clean(database, dry_run=True) == _clean(database) == 0
    _age(database, "knowledge_bases", base)
    assert _clean(database, dry_run=True) == _clean(database) == 1
    assert database.query("SELECT 1 FROM knowledge_bases WHERE id = %s", (base,)) == []


def test_the_cleanup_keeps_to_its_account(database, base) -> None:
    removal.trash_base(database.session, ADMIN, base)
    _age(database, "knowledge_bases", base)
    with psycopg.connect(database.dsn) as conn, conn.cursor() as cur:
        assert (
            retention_knowledge.erase_or_count_trashed_knowledge(
                cur, cache={}, account_id=OTHER_ACCOUNT, days=30, dry_run=False
            )
            == 0
        )
    assert database.query("SELECT count(*) FROM knowledge_bases") == [(1,)]


def test_an_extension_base_and_a_published_card_are_never_in_the_trash(database, base) -> None:
    card = _publish(database, base, "Breakfast")
    for statement, target in (
        ("UPDATE knowledge_cards SET deleted_at = now() WHERE id = %s", card),
        ("UPDATE knowledge_bases SET deleted_at = now() WHERE id = %s", base),
    ):
        with pytest.raises(psycopg.errors.CheckViolation):
            database.query(statement, (target,))
