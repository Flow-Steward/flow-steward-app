"""A website key through the real application, from the administrator's click to the answer.

The routes get their stores from the application, so only its real composition shows that
the store which reads knowledge and the store which issues keys are both there."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests._db_env import resolve_test_db_dsn
from tests.integration._inbound_oauth_world import CSRF, ORIGIN, build_world, oauth_environment

pytestmark = pytest.mark.integration

ROOT = "/api/knowledge-bases"


@pytest.fixture
def app(pg_conn, default_account, monkeypatch):
    from core.entrypoints.api.app_factory import create_app
    from core.infrastructure.db.platform_stores import PlatformControlScheduleStore

    assert pg_conn.info.dbname == "flow_steward_audit"
    oauth_environment(monkeypatch)
    people = build_world(pg_conn, resolve_test_db_dsn())
    app = create_app()
    app.state.local_auth_enabled_override = lambda: True
    app.state.external_auth_enabled_override = lambda: False
    app.state.people = people
    knowledge = PlatformControlScheduleStore(people.dsn)
    factories = app.state.runtime_container.service_factories
    factories["identity_store"] = lambda: people.store
    factories["schedule_store"] = lambda: knowledge
    try:
        yield app
    finally:
        pg_conn.rollback()
        people.cleanup()
        if getattr(knowledge, "_direct_conn", None) is not None:
            knowledge._direct_conn.close()


def _browser(app, who: str) -> TestClient:
    client = TestClient(app, base_url=ORIGIN)
    client.cookies.set("fs_session", app.state.people.users[who]["session"])
    client.cookies.set("fs_csrf", CSRF)
    client.headers.update({"origin": ORIGIN, "x-csrf-token": CSRF})
    return client


def test_an_administrator_makes_a_key_and_a_website_reads_with_it(app) -> None:
    admin = _browser(app, "admin")
    made = admin.post(ROOT, json={"name": "Goods of a test", "audience": "all_employees"})
    assert made.status_code == 200, made.text
    base = made.json()["id"]
    site = None
    try:
        wanted = {"name": "Test website", "base_ids": [base]}
        assert _browser(app, "operator").post(f"{ROOT}/sites", json=wanted).status_code == 403
        answer = admin.post(f"{ROOT}/sites", json=wanted)
        assert answer.status_code == 200, answer.text
        site = answer.json()
        website = TestClient(app, base_url=ORIGIN)
        website.headers["authorization"] = f"Bearer {site['secret']}"
        found = website.post("/api/knowledge-site/search", json={"query": "larch"})
        assert (found.status_code, found.json()["results"]) == (200, [])
        # The key opens nothing else of the platform.
        assert website.get(ROOT).status_code == 403
        assert admin.delete(f"{ROOT}/sites/{site['id']}").status_code == 200
        site = None
        assert (
            website.post("/api/knowledge-site/search", json={"query": "larch"}).status_code == 401
        )
    finally:
        if site:
            admin.delete(f"{ROOT}/sites/{site['id']}")
        app.state.people.sql("DELETE FROM knowledge_bases WHERE id = %s", (base,))
