"""An extension brings knowledge bases, from the archive to the search, on real PostgreSQL."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import psycopg
import pytest

from core.application.knowledge_base import publication
from core.application.knowledge_base.bases import create_base, get_base, list_bases
from core.application.knowledge_base.package_templates import list_templates
from core.application.knowledge_base.packages import base_id_of, card_id_of
from core.application.knowledge_base.queries import get_card, list_records
from core.application.knowledge_base.search import search
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.workflow_access import save_settings
from core.application.management.command_services import ExtensionBindingService
from core.application.management.errors import (
    ServiceError,
    ServiceForbiddenError,
    ServiceValidationError,
)
from core.application.management.query_services import ExtensionQueryService
from tests.integration._knowledge_world import clean_revisions, knowledge_database
from tests.support.content_packages import EXTENSION_ID, archive, package_files
from tests.support.knowledge_packages import TEMPLATE, base_file, base_files, card_file, in_package
from tests.support.platform_test_store import PlatformTestStore
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, person
from tests.unit.knowledge_base.system_example import example

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
ADMIN, VIEWER = person("anna"), person("vera")
OFF = lambda _account, _text: QueryVector(SemanticState.OFF)  # noqa: E731
GUIDE = base_id_of(ACCOUNT, EXTENSION_ID, "guide")
SHOP = base_id_of(ACCOUNT, EXTENSION_ID, "shop")
ARTIFACTS = {
    "knowledge_bases": [
        {"knowledge_base_id": "guide", "ref": "knowledge/guide/knowledge-base.yaml"},
        {"knowledge_base_id": "shop", "ref": "knowledge/shop/system-knowledge.yaml"},
    ],
    "knowledge_templates": [
        {"knowledge_template_id": "partners", "ref": "structures/partners.yaml"}
    ],
}


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


@pytest.fixture
def extensions(database, tmp_path, monkeypatch):
    root = tmp_path / "extensions"
    root.mkdir()
    monkeypatch.setenv("FS_EXTENSIONS_ROOT", str(root))
    logger = PlatformTestStore(database.dsn)
    yield ExtensionBindingService(
        get_logger=lambda: logger,
        get_operation_store=lambda: logger,
        resolve_extension_runtime_record=lambda _extension_id: (None, None),
        extension_identifier=lambda payload: str((payload or {}).get("extension_key") or ""),
        extension_operation_handler_mode=lambda *_args, **_kwargs: "extension",
        extension_operation_failure_status=lambda _invocation: 502,
        extension_query_service_factory=lambda *, bl, install_store, runtime_store: (
            ExtensionQueryService(
                get_logger=lambda: bl,
                get_install_store=lambda: install_store,
                get_runtime_store=lambda: runtime_store,
            )
        ),
    )
    direct = getattr(logger, "_direct_conn", None)
    if direct is not None:
        direct.close()


def _package(version: str = "1.0.0", guide: dict[str, str] | None = None, **changes: Any) -> bytes:
    import yaml

    files = {
        **in_package(base_files() if guide is None else guide, "knowledge/guide"),
        **in_package(example(), "knowledge/shop"),
        "structures/partners.yaml": yaml.safe_dump(TEMPLATE),
    }
    return archive(package_files(version, artifacts=changes or ARTIFACTS, files=files))


def _install(extensions, content: bytes):
    return extensions.install_extension_archive(filename="acme.zip", content=content, scope=ADMIN)


def _found(database, scope, query: str) -> list[tuple[str, str]]:
    answer = search(database.session, scope, query, embed=OFF)
    return [(item["base_name"], item["title"]) for item in answer["results"]]


def test_the_whole_life_of_the_bases_of_an_extension(database, extensions) -> None:
    ours = create_base(database.session, ADMIN, {"name": "Ours", "audience": "all_employees"})["id"]
    publication.publish_cards(
        database.session,
        ADMIN,
        ours,
        [{"title": "No signal", "description": "Our kit works in the garage only."}],
    )

    _install(extensions, _package())
    assert {item["id"] for item in list_bases(database.session, ADMIN)} == {ours, GUIDE, SHOP}
    base = get_base(database.session, ADMIN, GUIDE)
    assert (base["publisher"], base["extension_version"]) == ("Acme", "1.0.0")
    assert (base["audience"], base["workflow_read"]) == ("administrators", False)
    # The files are kept once, and no list carries them.
    ((kept, listed),) = database.query(
        "SELECT s.snapshot_jsonb ? 'files', r.descriptor_jsonb::text LIKE '%%Turn it on%%' "
        "FROM extension_artifact_snapshots s JOIN extension_releases r USING (release_id) "
        "WHERE s.artifact_id = 'guide'"
    )
    assert (kept, listed) == (True, False)
    projected = database.query(
        "SELECT projection_jsonb::text FROM extension_registry_projections "
        "WHERE artifact_kind = 'knowledge_base'"
    )
    assert len(projected) == 2
    assert not any("Turn it on" in text for (text,) in projected)

    # One question, both answers, each with the base it is from.
    assert set(_found(database, ADMIN, "no signal")) >= {
        ("Ours", "No signal"),
        ("Field guide", "No signal"),
    }
    assert _found(database, VIEWER, "no signal") == [("Ours", "No signal")]
    save_settings(database.session, ADMIN, GUIDE, {"audience": "all_employees"})

    # An update that cannot be published leaves everything as it was.
    changed = base_files({"first-setup": card_file("Hold the button for five seconds.")})
    with (
        patch(
            "core.application.knowledge_base.packages._audit",
            side_effect=RuntimeError("the database went away"),
        ),
        pytest.raises(ServiceError, match="previous version was preserved"),
    ):
        _install(extensions, _package("1.1.0", changed))
    assert get_base(database.session, ADMIN, GUIDE)["extension_version"] == "1.0.0"
    assert _found(database, VIEWER, "button") == []
    broken = {**changed, "knowledge-base.yaml": base_file(verified_on=None)}
    with pytest.raises(ServiceValidationError) as refused:
        _install(extensions, _package("1.1.0", broken))
    (told,) = refused.value.payload["errors"]
    assert "cards/first-setup.md" in told["message"]
    assert "verified_on" in told["message"]
    # What is wrong, without the content of the package.
    assert "Hold the button" not in told["message"]

    _install(extensions, _package("1.1.0", changed))
    assert get_base(database.session, VIEWER, GUIDE)["extension_version"] == "1.1.0"
    assert _found(database, VIEWER, "button") == [("Field guide", "First setup")]
    assert _found(database, VIEWER, "no signal") == [("Ours", "No signal")]
    card = get_card(database.session, VIEWER, GUIDE, card_id_of(GUIDE, "first-setup"))
    assert (card["revision"], card["verified_on"]) == (2, "2026-12-01")

    extensions.set_enabled_state(
        EXTENSION_ID, enabled=False, version="1.1.0", config=None, scope=ADMIN
    )
    assert _found(database, VIEWER, "button") == []
    assert list_templates(database.session, ADMIN) == []
    extensions.set_enabled_state(
        EXTENSION_ID, enabled=True, version="1.1.0", config=None, scope=ADMIN
    )
    assert _found(database, VIEWER, "button") == [("Field guide", "First setup")]

    (template,) = list_templates(database.session, ADMIN)
    chosen = {name: template[name] for name in ("extension_id", "template_id")}
    partners = create_base(database.session, ADMIN, {"name": "Partners", "template": chosen})
    assert partners["starting_categories"] == ["Hotels", "Hotels / Pets"]

    [(own,)] = database.query("SELECT id::text FROM knowledge_cards WHERE base_id = %s", (ours,))
    setup = card_id_of(GUIDE, "first-setup")
    linked = {
        "card_id": own,
        "title": "No signal",
        "description": "Our kit works in the garage only.",
        "relations": [{"kind": "related", "card_id": setup}],
    }
    publication.publish_cards(database.session, ADMIN, ours, [linked])
    links = "SELECT target_card_id::text FROM knowledge_relations WHERE source_card_id = %s"

    _workflow(database)
    plan = extensions.preview_extension_uninstall(EXTENSION_ID, scope=ADMIN)
    assert {
        (item["kind"], item["display_name"])
        for item in plan["remove"]
        if item["kind"].startswith("knowledge")
    } == {
        ("knowledge_base", "Field guide"),
        ("knowledge_base", "Quillmere online shop"),
        ("knowledge_template", "Partners"),
    }
    (affected,) = plan["affected"]
    assert (affected["kind"], affected["display_name"]) == ("workflow", "Nightly report")
    assert "Field guide" in affected["reason"]

    with pytest.raises(ServiceForbiddenError):
        extensions.uninstall_extension(EXTENSION_ID, scope=VIEWER, plan_revision=plan["revision"])
    extensions.uninstall_extension(EXTENSION_ID, scope=ADMIN, plan_revision=plan["revision"])
    left = {item["id"] for item in list_bases(database.session, ADMIN)}
    assert left == {ours, partners["id"]}
    assert _found(database, VIEWER, "no signal") == [("Ours", "No signal")]
    # The workflow is still there: it is the company's.
    assert database.query("SELECT 1 FROM registry_workflows WHERE workflow_id = 'nightly'")

    # Our own card still names the publisher's one: installed again, they are linked again.
    assert database.query(links, (own,)) == []
    _install(extensions, _package())
    assert get_base(database.session, ADMIN, GUIDE)["card_count"] == 2
    assert database.query(links, (own,)) == [(setup,)]


def _workflow(database) -> None:
    with psycopg.connect(database.dsn) as conn:
        conn.execute(
            "INSERT INTO registry_workflows (workflow_key, display_name, account_id) "
            "VALUES ('nightly', 'Nightly report', %s)",
            (ACCOUNT,),
        )
        conn.execute(
            "INSERT INTO registry_workflow_steps (owner_workflow_id, step_id, step_kind, override) "
            "VALUES ('nightly', 'ask', 'knowledge_base', jsonb_build_object('knowledge_base', "
            "jsonb_build_object('action', 'search', 'base_ids', jsonb_build_array(%s::text))))",
            (GUIDE,),
        )


def test_a_text_the_publisher_took_back_does_not_return_on_the_next_page(
    database, extensions
) -> None:
    first, second = "first-setup", "no-signal"
    old = {first: card_file(), second: card_file("A wrong price.", title="No signal")}
    more = {"other": card_file("Clean it.", title="Other care")}
    _install(extensions, _package("2.0.0", base_files({**old, **more})))
    page = list_records(database.session, ADMIN, GUIDE, limit=1)
    following = lambda: [  # noqa: E731
        (card["title"], card["revision"])
        for card in list_records(
            database.session, ADMIN, GUIDE, limit=9, cursor=page["next_cursor"]
        )["cards"]
    ]
    before = following()
    assert [title for title, _revision in before] == ["No signal", "Other care"]
    # An edit in the same package does not hide its card.
    edited = {"other": card_file("Clean it twice.", title="Other care")}
    _install(extensions, _package("2.1.0", base_files({first: old[first], **edited})))
    assert following() == before[1:]
    again = {second: card_file("A right price.", title="No signal")}
    _install(extensions, _package("2.2.0", base_files({first: old[first], **edited, **again})))
    assert following() == before[1:]
    for number in range(3, 9):
        more_edits = {"other": card_file(f"Clean it {number} times.", title="Other care")}
        files = base_files({first: old[first], **more_edits, **again})
        _install(extensions, _package(f"2.{number}.0", files))
    clean_revisions(database, keep=1)
    assert following() == before[1:]
    fresh = list_records(database.session, ADMIN, GUIDE)["cards"]
    assert [card["title"] for card in fresh] == ["First setup", "No signal", "Other care"]

    plan = extensions.preview_extension_uninstall(EXTENSION_ID, scope=ADMIN)
    extensions.uninstall_extension(EXTENSION_ID, scope=ADMIN, plan_revision=plan["revision"])


def test_the_upgrade_makes_the_same_columns(database) -> None:
    def state() -> list[Any]:
        return [
            sorted(database.query(query), key=repr)
            for query in (
                "SELECT column_name, data_type, is_nullable, column_default "
                "FROM information_schema.columns WHERE table_name = 'knowledge_bases'",
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'knowledge_bases'::regclass",
                "SELECT indexdef FROM pg_indexes WHERE tablename = 'knowledge_bases'",
            )
        ]

    database.query("DELETE FROM knowledge_bases")
    schema = state()
    database.query(
        "ALTER TABLE knowledge_bases DROP COLUMN package_extension_id CASCADE, "
        "DROP COLUMN package_artifact_id CASCADE, DROP COLUMN package_version, "
        "DROP COLUMN package_publisher, DROP COLUMN package_sha256, "
        "DROP COLUMN starting_categories"
    )
    migration = ROOT / "db/migrations/20261223010100_knowledge_packages.sql"
    for _ in range(2):
        with psycopg.connect(database.dsn) as conn:
            conn.execute(migration.read_text(encoding="utf-8"))
    assert state() == schema
