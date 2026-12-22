"""The HTTP surface: routes reach the right command and refusals keep their code."""

from __future__ import annotations

import base64
import csv
import io

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from core.application.extensions.artifact_dataset_plane_v2 import ArtifactDatasetPlane
from core.application.extensions.artifact_storage import create_storage_adapter
from core.application.knowledge_base.semantic import SemanticIndex, SemanticState
from core.entrypoints.api import knowledge_base
from tests.unit.knowledge_base.knowledge_world import USERS, World, person
from tests.unit.knowledge_base.system_example import ORDER, example

ROOT = "/api/knowledge-bases"


@pytest.fixture
def world(monkeypatch) -> World:
    world = World()
    monkeypatch.setattr(knowledge_base, "postgres_session", lambda _store: world.session)
    monkeypatch.setattr(SemanticIndex, "_key", lambda _self, _account: None)
    monkeypatch.setattr(SemanticIndex, "state", lambda _self, _account: SemanticState.OFF)
    return world


@pytest.fixture
def call(world: World):
    who = {"name": "anna"}
    app = FastAPI()
    app.include_router(
        knowledge_base.create_api_knowledge_base_router(
            knowledge_store=lambda: None,
            request_scope=lambda _request: person(who["name"]),
            service_error_response=lambda exc: JSONResponse(exc.payload, exc.status_code),
            api_error_response=lambda exc: JSONResponse({"error": str(exc)}, 500),
            artifact_plane=ArtifactDatasetPlane(
                storage=create_storage_adapter({"backend": "memory"})
            ),
        )
    )
    client = TestClient(app)

    def send(name: str, method: str, path: str, body=None, expect: int = 200, **form):
        who["name"] = name
        response = client.request(method, ROOT + path, json=body, **form)
        assert response.status_code == expect, response.text
        return response if path.find("/export") > 0 else response.json()

    return send


def test_from_an_empty_account_to_a_published_card(call) -> None:
    empty = call("anna", "GET", "")
    assert empty["bases"] == [] and len(empty["people"]) == len(USERS)
    assert empty["search"] == {
        "state": "off",
        "waiting": 0,
        "languages": empty["search"]["languages"],
        "can_manage": True,
    }
    base = call("anna", "POST", "", {"name": "Services", "audience": "all_employees"})["id"]
    draft = call("oleg", "POST", f"/{base}/drafts", {"cards": [{"title": "Pets"}]})
    where = f"/{base}/drafts/{draft['draft_id']}"
    call("oleg", "POST", f"{where}/submit", {"expected_revision": 1})
    assert [row["id"] for row in call("anna", "GET", "/review")["drafts"]] == [draft["draft_id"]]
    refused = call("anna", "POST", f"{where}/publish", {"expected_revision": 1}, 400)
    assert refused["code"] == "knowledge_card_incomplete"
    call("anna", "POST", f"{where}/return", {"comment": "Describe the rule"})
    [mine] = call("oleg", "GET", f"/{base}/drafts")["drafts"]
    assert (mine["status"], mine["comment"]) == ("returned", "Describe the rule")
    card = {"title": "Pets", "description": "Dogs stay free"}
    done = call("anna", "POST", f"/{base}/publish", {"cards": [card]})
    card_id = done["cards"][0]["card_id"]
    assert call("vera", "GET", f"/{base}/cards")["total"] == 1
    assert call("vera", "GET", f"/{base}/cards/{card_id}")["description"] == "Dogs stay free"
    found = call("vera", "POST", "/search", {"query": "dogs"})
    assert (found["status"], found["warnings"][0]["code"]) == ("found", "semantic_off")
    assert "people" not in repr(call("vera", "GET", "")["people"])


def test_a_viewer_reads_and_reports_but_changes_nothing(call) -> None:
    base = call("anna", "POST", "", {"name": "Services", "audience": "all_employees"})["id"]
    card = {"title": "Pets", "description": "Dogs"}
    done = call("anna", "POST", f"/{base}/publish", {"cards": [card]})
    card_id = done["cards"][0]["card_id"]
    for method, path, body in (
        ("POST", "", {"name": "Mine"}),
        ("PATCH", f"/{base}", {"name": "Mine"}),
        ("DELETE", f"/{base}", None),
        ("POST", f"/{base}/archive", {}),
        ("POST", f"/{base}/transfer", {"to_user_id": USERS["vera"][0]}),
        ("POST", f"/{base}/publish", {"cards": [card]}),
        ("POST", f"/{base}/drafts", {"cards": [card]}),
        ("POST", f"/{base}/cards/{card_id}/unpublish", None),
        ("DELETE", f"/{base}/cards/{card_id}", None),
        ("DELETE", f"/{base}/cards/{card_id}/report", None),
        ("GET", "/review", None),
        ("GET", "/unanswered", None),
        ("GET", f"/{base}/cards?withdrawn=true", None),
    ):
        call("vera", method, path, body, 403)
    call("vera", "POST", f"/{base}/cards/{card_id}/report", {"message": "Cats too"})
    [report] = call("anna", "GET", "/review")["reports"]
    assert (report["message"], report["reported_by"]) == ("Cats too", "vera")
    call("anna", "DELETE", f"/{base}/cards/{card_id}/report")
    assert call("anna", "GET", "/review")["reports"] == []


def test_unanswered_questions_can_be_dismissed(call) -> None:
    call("vera", "POST", "/search", {"query": "Is there parking?"})
    [question] = call("anna", "GET", "/unanswered")["questions"]
    assert question["question"] == "Is there parking?"
    call("anna", "DELETE", f"/unanswered/{question['id']}")
    assert call("anna", "GET", "/unanswered")["questions"] == []


def test_export_is_plain_text_a_spreadsheet_does_not_run(call) -> None:
    base = call("anna", "POST", "", {"name": "Services", "audience": "all_employees"})["id"]
    source = {"title": "Rules", "url": "https://example.com/r"}
    cards = [
        {"title": "=1+1", "description": "Dogs", "tags": ["a", "b"], "sources": [source]},
        {"title": "Alpha", "description": "# Text"},
    ]
    call("anna", "POST", f"/{base}/publish", {"cards": cards})
    sheet = call("vera", "GET", f"/{base}/export?format=csv")
    assert "attachment" in sheet.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(sheet.content.decode("utf-8-sig"))))
    assert [row["title"] for row in rows] == ["'=1+1", "Alpha"]
    assert (rows[0]["tags"], rows[0]["sources"]) == ("a; b", "Rules (https://example.com/r)")
    text = call("vera", "GET", f"/{base}/export?format=markdown").text
    assert text.startswith("# Services\n\n## =1+1") and "- Rules (https://example.com/r)" in text
    call("vera", "GET", f"/{base}/export?format=pdf", expect=400)


def test_a_kind_of_link_from_its_name_to_a_list(call) -> None:
    raw = {"name": "Suits", "reverse_name": "Suitable", "meaning": "An easy choice"}
    kind = call("anna", "POST", "/relation-kinds", raw)
    assert call("oleg", "POST", "/relation-kinds", {**raw, "name": "X"}, 403)["code"]
    base = call("anna", "POST", "", {"name": "Tours", "audience": "all_employees"})["id"]
    cards = [
        {"title": "Pensioners", "description": "A group", "card_key": "group"},
        {
            "title": "Promenade walk",
            "description": "Flat and short",
            "relations": [{"kind": "Suits", "card_key": "group"}],
        },
    ]
    call("anna", "POST", f"/{base}/publish", {"cards": cards})
    listed = call("vera", "GET", f"/{base}/cards")["cards"]
    group = next(card["card_id"] for card in listed if card["title"] == "Pensioners")
    offered = call("oleg", "GET", f"/{base}/link-targets?kind={kind['kind']}&text=pens")
    assert [card["card_id"] for card in offered["cards"]] == [group]
    query = f"linked_to={group}&link_kind={kind['kind']}:in"
    page = call("vera", "GET", f"/{base}/cards?{query}")
    assert [card["title"] for card in page["cards"]] == ["Promenade walk"]
    assert page["linked_to"]["title"] == "Pensioners"
    assert call("vera", "GET", f"/{base}/cards?{query}&link_hops=2")["total"] == 0
    linked = {"card_id": group, "kinds": ["Suits"], "hops": 1}
    found = call("vera", "POST", "/search", {"query": "walk", "linked_to": linked})
    assert [hit["title"] for hit in found["results"]] == ["Promenade walk"]
    refused = call("vera", "GET", f"/{base}/cards?linked_to={group}&link_hops=5", expect=400)
    assert refused["code"] == "knowledge_filter_invalid"
    change = {"revision": kind["revision"], "hidden": True}
    assert call("anna", "PATCH", f"/relation-kinds/{kind['kind']}", change)["hidden"]
    refused = call("anna", "DELETE", f"/relation-kinds/{kind['kind']}", expect=409)
    assert (refused["code"], refused["cards"]) == ("knowledge_relation_kind_in_use", 1)
    assert len(call("vera", "GET", "/relation-kinds")["kinds"]) == 5


def test_a_proposed_kind_is_confirmed_with_its_draft(call) -> None:
    base = call("anna", "POST", "", {"name": "Tours", "audience": "all_employees"})["id"]
    body = {
        "cards": [
            {"title": "Pensioners", "card_key": "group"},
            {"title": "Walk", "relations": [{"kind": "Suits", "card_key": "group"}]},
        ],
        "proposals": {"relation_kinds": [{"name": "Suits", "meaning": "A good choice"}]},
    }
    draft = call("oleg", "POST", f"/{base}/drafts", body)
    [proposal] = draft["proposals"]["relation_kinds"]
    path = f"/{base}/drafts/{draft['draft_id']}/relation-kinds/{proposal['kind']}"
    call("oleg", "POST", path, {}, 403)
    call("anna", "POST", path, {"expected_revision": 1})
    names = [kind["name"] for kind in call("vera", "GET", "/relation-kinds")["kinds"]]
    assert names[-1] == "Suits"


def test_a_system_description_is_imported_and_exported_as_its_folder(call) -> None:
    raw = {"name": "The shop", "audience": "all_employees", "kind": "system"}
    base = call("anna", "POST", "", raw)["id"]
    files = example()
    shown = call("anna", "POST", f"/{base}/import", {"files": files})
    assert shown["ready"] and shown["to_save"] == len(files) - 1 and shown["draft_id"] is None
    assert call("anna", "GET", f"/{base}/drafts")["drafts"] == []

    broken = {name: text for name, text in files.items() if name != ORDER}
    refused = call("anna", "POST", f"/{base}/import", {"files": broken, "save": True}, 400)
    assert refused["code"] == "knowledge_import_invalid"
    # An operator prepares the draft, an administrator publishes it, and a viewer does neither.
    call("vera", "POST", f"/{base}/import", {"files": files}, 403)
    draft = call("oleg", "POST", f"/{base}/import", {"files": files, "save": True})["draft_id"]
    call("anna", "POST", f"/{base}/drafts/{draft}/publish", {"expected_revision": 1})

    system = call("vera", "GET", f"/{base}")["system"]
    assert system["manifest"]["environment"] == "production" and system["card_id"]
    exported = call("vera", "GET", f"/{base}/export?format=folder")
    assert exported.headers["content-type"] == "application/zip"
    assert 'filename="quillmere-shop.zip"' in exported.headers["content-disposition"]
    archive = base64.b64encode(exported.content).decode()
    again = call("anna", "POST", f"/{base}/import", {"archive": archive})
    assert {card["change"] for card in again["cards"]} == {"unchanged"} and not again["to_save"]


@pytest.mark.parametrize("caller", ["page", "assistant"])
def test_an_upload_for_administrators_closes_the_stored_file_or_is_refused(call, caller) -> None:
    base = call("anna", "POST", "", {"name": "Tools", "audience": "all_employees"})["id"]

    def upload(name: str, closed: bool, expect: int = 200) -> dict:
        if caller == "page":
            form = {
                "data": {"admins_only": str(closed).lower()},
                "files": {"file": ("prices.txt", b"Drill 12", "text/plain")},
            }
            return call(name, "POST", f"/{base}/files", None, expect, **form)
        body = {"filename": "prices.txt", "admins_only": closed}
        body["content_base64"] = base64.b64encode(b"Drill 12").decode()
        return call(name, "POST", f"/{base}/files/encoded", body, expect)

    stored = upload("anna", False)
    assert (stored["repeated"], stored["admins_only"]) == (False, False)
    refused = upload("oleg", True, 403)
    assert refused["code"] == "knowledge_file_close_forbidden"
    assert "“prices.txt”" in refused["error"]
    closed = upload("anna", True)
    assert (closed["file_id"], closed["closed_now"]) == (stored["file_id"], True)
    kept = upload("oleg", False)
    assert (kept["admins_only"], kept["closed_now"]) == (True, False)
    assert "Only administrators can open it" in kept["notice"]
