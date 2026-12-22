"""Versions of saved dataset queries on real PostgreSQL (ADR 0086 section 16)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import psycopg
import pytest

from core.application.auth.config import DEFAULT_WORKSPACE_ID
from core.application.datasets.query_versions import resolve_query_version
from core.application.management.errors import ServiceConflictError
from core.application.registry.db_store import RegistryDBStore
from tests.integration._knowledge_world import ROOT, knowledge_database

pytestmark = pytest.mark.integration

MIGRATION = Path(ROOT) / "db/migrations/20261222210000_dataset_query_versions.sql"
DATASET = "bookings"


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


class _Store(RegistryDBStore):
    def list_dataset_connectors(self) -> list[dict]:
        return [{"connector_id": "sql-db", "query_language": "sql"}]


@pytest.fixture(scope="module")
def store(database):
    registry = _Store(database.dsn)
    registry.save_dataset(
        {
            "dataset_id": DATASET,
            "workspace_id": DEFAULT_WORKSPACE_ID,
            "display_name": "Bookings",
            "connector_id": "sql-db",
            "availability_mode": "specific_projects_only",
            "metadata_jsonb": {
                "dataset_connector": {"connector_id": "sql-db"},
                "resource_scope_jsonb": {
                    "version": 1,
                    "resources": [{"resource_id": "public.bookings", "columns": ["id", "day"]}],
                },
            },
        }
    )
    try:
        yield registry
    finally:
        if registry._pool is not None:
            registry._pool.closeall()
        elif registry._conn is not None:
            registry._conn.close()


def _query(name: str, sql: str = "SELECT id FROM public.bookings WHERE id > 1", **values: Any):
    return {
        "query_template_id": name,
        "dataset_id": DATASET,
        "display_name": "Arrivals",
        "query_definition_jsonb": {"sql": sql},
        **values,
    }


def _resolved_sql(store, name: str, version: int | None) -> str:
    template = store.get_dataset_query_template(name)
    row = resolve_query_version(store, template, version, unapproved_allowed=lambda: False)
    return row["query_definition_jsonb"]["sql"]


def test_edit_does_not_change_existing_workflow(store) -> None:
    first = store.save_dataset_query_template(_query("q-edit"), approved_by="anna")
    second = store.save_dataset_query_template(
        _query("q-edit", "SELECT id FROM public.bookings WHERE id > 2"), approved_by="anna"
    )

    assert (first["version"], second["version"]) == (1, 2)
    assert _resolved_sql(store, "q-edit", 1).endswith("id > 1")
    assert _resolved_sql(store, "q-edit", 2).endswith("id > 2")
    assert store.get_dataset_query_template("q-edit")["approved_version"] == 2


def test_only_new_content_makes_a_version_and_only_a_named_person_approves(store) -> None:
    # The payload cannot approve itself.
    created = store.save_dataset_query_template(
        _query("q-token", approved_by="mallory", approved_at="2026-01-01"), origin="token"
    )
    assert created["version"] == 1 and created["approved_by"] == ""

    # A rename by the administrator is neither a version nor an approval.
    renamed = store.save_dataset_query_template(
        _query("q-token", display_name="Arrivals per day"), approved_by="anna", origin="browser"
    )
    assert renamed["version"] == 1
    head = store.get_dataset_query_template("q-token")
    assert head["display_name"] == "Arrivals per day"
    assert (head["approved_at"], head["approved_version"], head["version_origin"]) == (
        None,
        None,
        "token",
    )

    # The explanation is part of what is approved.
    explained = store.save_dataset_query_template(
        _query("q-token", explanation_jsonb={"measure": "People who arrive"}), origin="token"
    )
    assert explained["version"] == 2
    approved = store.approve_dataset_query_version(
        "q-token", 2, approved_by="anna", knowledge_cards=[]
    )
    assert approved["approved_by"] == "anna" and approved["approved_at"]
    again = store.approve_dataset_query_version(
        "q-token", 2, approved_by="oleg", knowledge_cards=[]
    )
    assert (again["approved_by"], again["approved_at"]) == ("anna", approved["approved_at"])
    assert store.get_dataset_query_template("q-token")["approved_version"] == 2
    assert [row["version"] for row in store.list_dataset_query_versions("q-token")] == [2, 1]


def test_removed_parameters_stay_removed(store) -> None:
    schema = {"type": "object", "properties": {"day": {"type": "string"}}}
    with_day = "SELECT id FROM public.bookings WHERE day = :day"
    store.save_dataset_query_template(_query("q-params", with_day, params_schema_jsonb=schema))
    store.save_dataset_query_template(_query("q-params", params_schema_jsonb={}))

    assert store.get_dataset_query_version("q-params", 1)["params_schema_jsonb"] == schema
    assert store.get_dataset_query_version("q-params", 2)["params_schema_jsonb"] == {}


def test_two_people_saving_at_once_do_not_overwrite_each_other(store, monkeypatch) -> None:
    store.save_dataset_query_template(_query("q-race"))
    stale = store.get_dataset_query_template("q-race")
    store.save_dataset_query_template(_query("q-race", "SELECT id FROM public.bookings LIMIT 2"))

    monkeypatch.setattr(store, "get_dataset_query_template", lambda *_a, **_k: dict(stale))
    with pytest.raises(ServiceConflictError, match="Reload"):
        store.save_dataset_query_template(
            _query("q-race", "SELECT id FROM public.bookings LIMIT 3")
        )
    monkeypatch.undo()
    assert store.get_dataset_query_template("q-race")["version"] == 2


def test_a_query_keeps_its_dataset_and_cannot_pose_as_an_extensions(store) -> None:
    store.save_dataset_query_template(_query("q-owner"))
    with pytest.raises(ValueError, match="another dataset"):
        store.save_dataset_query_template({**_query("q-owner"), "dataset_id": "other"})
    forged = {"projection_bridge": {"install_id": "install-1", "immutable": True}}
    for name in ("q-owner", "q-forged"):
        with pytest.raises(ValueError, match="immutable"):
            store.save_dataset_query_template(_query(name, validation_result_jsonb=forged))


def test_an_extensions_queries_are_versioned_by_its_release(store) -> None:
    owned = {"projection_bridge": {"install_id": "install-1", "immutable": True}}
    for _ in range(2):
        store.save_dataset_query_template(
            _query("extension.install-1.q", validation_result_jsonb=owned),
            author="extension-install:install-1",
        )

    assert store.list_dataset_query_versions("extension.install-1.q") == []
    assert _resolved_sql(store, "extension.install-1.q", None).endswith("id > 1")


def test_the_migration_keeps_what_ran_before(database, store) -> None:
    """A query from before the versions: its text becomes an approved legacy version."""
    store.save_dataset_query_template(_query("q-old"))
    owned = {"projection_bridge": {"install_id": "install-2", "immutable": True}}
    store.save_dataset_query_template(
        _query("extension.install-2.q", validation_result_jsonb=owned),
        author="extension-install:install-2",
    )
    text = MIGRATION.read_text(encoding="utf-8")
    with psycopg.connect(database.dsn) as conn:
        conn.execute("DELETE FROM dataset_query_versions WHERE query_template_id = 'q-old'")
        conn.execute(
            "UPDATE dataset_query_templates SET version = 4 WHERE query_template_id = 'q-old'"
        )
    for _ in range(2):
        with psycopg.connect(database.dsn) as conn:
            conn.execute(text)

    head = store.get_dataset_query_template("q-old")
    assert (head["version"], head["legacy_version"], head["approved_by"]) == (4, 4, "upgrade")
    store.save_dataset_query_template(_query("q-old", "SELECT id FROM public.bookings LIMIT 9"))
    assert _resolved_sql(store, "q-old", None).endswith("id > 1")

    extension = store.get_dataset_query_template("extension.install-2.q")
    assert extension["legacy_version"] is None
    assert store.list_dataset_query_versions("extension.install-2.q") == []


def test_the_migration_creates_the_baseline_objects(database) -> None:
    describe = """
        SELECT table_name, column_name, data_type, is_nullable, column_default
          FROM information_schema.columns
         WHERE table_name IN ('dataset_query_versions', 'dataset_query_templates')
         ORDER BY 1, 2
    """
    constraints = """
        SELECT pg_get_constraintdef(oid) FROM pg_constraint
         WHERE conrelid = 'dataset_query_versions'::regclass ORDER BY 1
    """
    with psycopg.connect(database.dsn) as conn:
        read = lambda: [conn.execute(q).fetchall() for q in (describe, constraints)]  # noqa: E731
        before = read()
        conn.execute("DROP TABLE dataset_query_versions")
        conn.execute("ALTER TABLE dataset_query_templates DROP COLUMN legacy_version")
        conn.execute(MIGRATION.read_text(encoding="utf-8"))
        assert read() == before
        conn.rollback()
